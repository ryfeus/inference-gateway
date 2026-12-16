"""Phase 23 open-loop trials, operating only on the isolated pair."""

import asyncio
import json
import sys
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path

import httpx
from failover_cases import POLICIES, Case, Offer
from failover_trial import Driver, metrics
from prefix_cache import body
from prefix_cache_report import total
from residency_cases import describe, digest, groups
from route_cases import ORDERS, PRESSURE, Residency, placement, predict, require, seeds, trace
from route_trial import Client, now, save, wait
from trial import sample

SINGLE = ("native", "hold", "refresh", "off")


def routes(rep):
    for order in ORDERS[:: 1 if rep % 2 == 0 else -1]:
        for policy in PRESSURE[rep:] + PRESSURE[:rep]:
            shocks = ("cold", "delay", "clean") if rep % 2 else ("clean", "cold", "delay")
            for shock in shocks:
                yield order, policy, shock


@dataclass(frozen=True)
class Scenario(Case):
    mode: str = "base"

    @property
    def name(self):
        return f"{self.mode}-{self.prefix}-{super().name}"

    def offers(self):
        rows = super().offers()
        if self.mode in ("intact", "kill"):
            return [o for o in rows if o.role != "probe"]
        if self.mode == "sustained":
            start = len(rows)
            for i in range(32):
                rows.append(
                    Offer(start + i, 200 + 125 * i, "sustained", 1, self.base + i % 8, 1024, 4)
                )
        return sorted(rows, key=lambda o: o.at)


def scenarios(rep, failure):
    if failure:
        for mode in ("intact", "kill"):
            yield Scenario(rep, 8192, 0, 0, "healthy", "reject", mode)
        return
    faults = ("healthy", "saturation", "429", "503")
    policies = POLICIES[rep:] + POLICIES[:rep]
    for size, busy, fault, policy in product(
        (1024, 8192), (0, 4), faults[rep:] + faults[:rep], policies
    ):
        yield Scenario(rep, size, 5, busy, fault, policy)
    for fault, policy in product(("429", "503"), policies):
        yield Scenario(rep, 8192, 5, 4, fault, policy, "sustained")


async def drain(lab, before, completed, dead=False):
    for _ in range(100):
        after = await metrics(lab, dead)
        if all(
            (dead and h == 0)
            or (total(b, "vllm:request_success_total") or 0)
            - (total(a, "vllm:request_success_total") or 0)
            == n
            for h, (a, b, n) in enumerate(zip(before, after, completed, strict=True))
        ):
            return after
        await asyncio.sleep(0.1)
    raise ValueError("Unreconciled completions")


async def residency(lab, arm):
    window = json.loads(Path("experiments/residency-window.json").read_bytes())

    def encode(text):
        return lab.tokenizer.encode(text, add_special_tokens=False).ids

    async def request(ids, outputs):
        return await sample(
            lab.client, lab.urls[0], dict(body(ids), max_tokens=outputs), kind="completion"
        )

    async def reset(target):
        (lab.root / "target.json").write_text(json.dumps(target))
        await lab.reset()

    async def serve(row, epoch):
        meta = describe(row)
        await wait(epoch + 1000 * row["at"])
        meta["sent"] = (now() - epoch) / 1000
        meta["response"] = await request(row["ids"], row["outputs"])
        meta["end"] = (now() - epoch) / 1000
        return meta

    warm = await request([1001] * 288, 4)
    require(warm["ok"], "Warm-up failed")
    await drain(lab, [""], [1])
    for kind, seed, length, rows in groups(encode, window, arm):
        tag = f"{kind}-{seed}-{length}"
        key = next(r for r in rows if r["role"] == "hot")
        target = dict(
            tag=tag, protect=arm == "hold", length=length, sha=digest(key["ids"][:length])
        )
        await reset(target)
        before = await lab.metrics()
        epoch = now()
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(serve(r, epoch)) for r in rows]
        data = [t.result() for t in tasks]
        after = await drain(lab, before, [sum(r["response"]["ok"] for r in data)])
        await reset(None)
        probe = None
        if arm == "hold":
            probe = await request(key["ids"], 1)
            await drain(lab, after, [1])
        save(lab.root, tag, dict(target=target, rows=data, before=before, after=after, probe=probe))
        print(arm, tag, len(data), flush=True)


class Lane:
    """No normal serialization. Only the matched delay closes the submission gate."""

    def __init__(self):
        self.ready = asyncio.Event()
        self.ready.set()
        self.pending = {}

    def admit(self, seq, service, delay):
        require(seq not in self.pending, "Duplicate offer")
        self.pending[seq] = (seq, service, None)
        if delay:
            self.ready.clear()

    async def run(self, seq, epoch, request, pause=None):
        if pause is None:
            await self.ready.wait()
        _, service, start = self.pending[seq]
        require(start is None, "Duplicate dispatch")
        start = now() - epoch
        self.pending[seq] = (seq, service, start)
        try:
            if pause is None:
                result = dict(await request(), status="ok")
            else:
                require(pause > 0, "Unmatched delay")
                await wait(epoch + start + pause)
                result = dict(status="delay", service=now() - epoch - start)
            return dict(result, start=start, finish=now() - epoch)
        finally:
            del self.pending[seq]
            if pause is not None:
                self.ready.set()


async def cascade(lab, rep, slots, order, policy, shock, costs, pause):
    items = trace(rep, order)
    prepared = [lab.prompt(r.prefix, r.key, 100 + r.seq) for r in items]
    initial = seeds(rep, order)
    residents = [Residency(slots * 1024, g) for g in initial]
    lanes = [Lane(), Lane()]
    out = [None] * len(items)
    await lab.reset()

    async def prime(h):
        return [await lab.request(h, lab.prompt(n, key, 0)) for key, n in initial[h]]

    primed = await asyncio.gather(prime(0), prime(1))
    require(not any(r["hit"] for lane in primed for r in lane), "Warm prime")
    await asyncio.sleep(0.25)
    before = await lab.metrics()
    epoch = now()

    async def serve(item, h, row, delay):
        result = await lanes[h].run(
            item.seq, epoch, lambda: lab.request(h, prepared[item.seq]), pause if delay else None
        )
        if not delay:
            residents[h].touch(item.key, item.prefix)
        out[item.seq] = {**row, **result}

    async with asyncio.TaskGroup() as tg:
        for item in items:
            await wait(epoch + item.at)
            dispatch = now() - epoch
            estimates = predict(
                item, dispatch, [lane.pending.values() for lane in lanes], residents, costs
            )
            h = placement(item, policy, shock, estimates, dispatch)
            row = dict(
                asdict(item),
                dispatch=dispatch,
                estimates=estimates,
                lane=h,
                sha=prepared[item.seq][2],
                label=prepared[item.seq][1],
            )
            if h is None:
                out[item.seq] = dict(row, status="rejected", finish=dispatch)
            else:
                delay = item.phase == "trigger" and shock == "delay"
                require(not delay or pause is not None, "Missing cold control")
                lanes[h].admit(item.seq, estimates[h]["service"], delay)
                tg.create_task(serve(item, h, row, delay))
    require(all(out) and not any(lane.pending for lane in lanes), "Undrained route")
    after = await drain(
        lab, before, [sum(r["lane"] == h and r["status"] == "ok" for r in out) for h in range(2)]
    )
    name = f"{order}-{policy}-{shock}"
    save(
        lab.root,
        name,
        dict(
            rep=rep,
            slots=slots,
            order=order,
            policy=policy,
            shock=shock,
            pause=pause,
            primed=primed,
            rows=out,
            before=before,
            after=after,
        ),
    )
    print(name, len(out), flush=True)
    return next(r["service"] for r in out if r["phase"] == "trigger")


class Signal(list):
    def __init__(self, path):
        super().__init__()
        self.path = path

    def append(self, value):
        super().append(value)
        if len(self) == 1:
            with self.path.open("x") as f:
                print(time.monotonic_ns(), file=f)


class BatchedDriver(Driver):
    def __init__(self, case, client, urls, root):
        super().__init__(case, client, urls)
        self.locks = [nullcontext(), nullcontext()]
        self.root = root
        self.errors = {}

    async def attempt(self, offer, a, payload, first):
        if self.case.mode == "kill" and offer.safe:
            a.events = Signal(self.root / "first-token")
        try:
            await super().attempt(offer, a, payload, first)
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            # The historical parser raises its own exception on silent EOF.
            self.errors[offer.seq] = (
                "silent_eof" if str(exc) == "Truncated completion" else type(exc).__name__
            )
            raise
        finally:
            a.events = list(a.events)


async def failover(lab, case):
    offers = case.offers()
    prepared = {o.seq: lab.prompt(o.prefix, o.key, 100 + o.seq) for o in offers}
    await lab.reset()

    async def prime(h):
        return [await lab.request(h, lab.prompt(n, key, 0)) for key, n in case.prime(h)]

    primed = await asyncio.gather(prime(0), prime(1))
    require(not any(r["hit"] for lane in primed for r in lane), "Warm prime")
    await asyncio.sleep(0.25)
    before = await lab.metrics()
    driver = BatchedDriver(case, lab.client, lab.urls, lab.root)

    async def serve(o):
        payload, label, sha = prepared[o.seq]
        payload.update(max_tokens=o.outputs, stream=True, stream_options={"include_usage": True})
        row = await driver.run(o, payload)
        return dict(row, sha=sha, label=label, error=driver.errors.get(o.seq))

    async with asyncio.TaskGroup() as tg:
        tasks = [tg.create_task(serve(o)) for o in offers]
    rows = [t.result() for t in tasks]
    require(not any(driver.pending), "Undrained failover")
    done = [
        sum(a["complete"] and a["lane"] == h for r in rows for a in r["attempts"]) for h in range(2)
    ]
    after = await drain(lab, before, done, case.mode == "kill")
    save(
        lab.root,
        case.name,
        dict(case=asdict(case), primed=primed, rows=rows, before=before, after=after),
    )
    print(case.name, len(rows), flush=True)


async def main(trial, peer, cell, path):
    from tokenizers import Tokenizer

    arm, number = cell.split("-")
    rep = int(number)
    hosts = ["127.0.0.1"] if arm in SINGLE else [trial, peer]
    async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
        lab = Client(
            client,
            [f"http://{ip}:8001" for ip in hosts],
            Path(path),
            Tokenizer.from_file("/model/tokenizer.json"),
        )
        if arm in SINGLE:
            return await residency(lab, arm)
        for h in range(2):
            await lab.request(h, lab.prompt(1024, 90000 + h, 0))
        if arm in ("tight", "spare"):
            costs = await lab.calibration(rep, [1024])
            pause = None
            for order, policy, shock in routes(rep):
                ms = await cascade(
                    lab,
                    rep,
                    16 + int(arm == "spare"),
                    order,
                    policy,
                    shock,
                    costs,
                    pause if shock == "delay" else None,
                )
                if shock == "cold":
                    pause = ms
            await lab.reset()
        else:
            require(arm in ("refusals", "failure"), "Unknown trial")
            for case in scenarios(rep, arm == "failure"):
                await failover(lab, case)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
