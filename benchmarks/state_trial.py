"""Phase 8 loopback HTTP workloads over the exact Phase 7 text cases."""

import argparse
import concurrent.futures
import json
import random
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from decision_cases import CONFIG, case, control, fingerprint
from decision_trial import save

URL = "http://127.0.0.1:8000"


def call(method, path, body=None, expected=200):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        URL + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=300) as response:
            status = response.status
            raw = response.read()
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read()
    elapsed = (time.perf_counter() - start) * 1000
    result = json.loads(raw)
    if status != expected:
        raise RuntimeError(
            f"{method} {path.split('/')[1]} returned {status}, expected {expected}. "
            f"{str(result)[:300]}"
        )
    return dict(status=status, ms=elapsed, result=result)


def register(text, tier="gpu"):
    return call("POST", "/states", {"state": text, "tier": tier})


def handle(receipt):
    return receipt["result"]["state_id"]


def delete(h):
    return call("DELETE", "/states/" + h)


def query(h, questions, mode="single", **kwargs):
    return call(
        "POST", f"/states/{h}/decisions", dict(questions=questions, batching=mode, **kwargs)
    )


def health():
    return call("GET", "/health")["result"]


def wait_health(predicate):
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if predicate(health()):
            return
        time.sleep(0.004)
    raise RuntimeError("The requested queue condition was not observed")


def many(tasks, parallel):
    if not parallel:
        return [fn(*args) for fn, args in tasks]
    barrier = threading.Barrier(len(tasks))

    def launch(task):
        fn, args = task
        barrier.wait()
        return fn(*args)

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        return list(pool.map(launch, tasks))


def group(tasks, parallel=False):
    start = time.perf_counter()
    rows = many(tasks, parallel)
    return dict(rows=rows, seconds=time.perf_counter() - start)


def ref(state, questions, reuse):
    return call("POST", "/reference", dict(state=state, questions=questions, reuse=reuse))


def warm():
    p, _ = control(2)
    ref(p["state"], p["questions"], True)
    r = register(p["state"])
    query(handle(r), p["questions"])
    delete(handle(r))


def primary(out, tok):
    shapes = [(size, n, 8, 1) for size in CONFIG["state_tokens"] for n in CONFIG["questions"]]
    for repeat in range(3):
        random.Random(CONFIG["seed"] + repeat).shuffle(shapes)
        for shape in shapes:
            payload, gold = case(shape, 0, tok)
            text, qs = payload["state"], payload["questions"]
            singles = [{k: q} for k, q in qs.items()]
            row = dict(
                shape=shape,
                repeat=repeat,
                digest=fingerprint(payload),
                gold=dict(zip(qs, gold, strict=True)),
                registrations={},
                modes={},
            )
            handles = {}
            order = ["full_independent", "native_joint"]
            for tier in ("gpu", "cpu"):
                r = register(text, tier)
                handles[tier] = handle(r)
                row["registrations"][tier] = {
                    k: v for k, v in r["result"].items() if k != "state_id"
                }
                row["registrations"][tier]["client_ms"] = r["ms"]
                order.extend(tier + "_" + m for m in ("serial", "joint", "batch"))
            random.Random(f"{shape}-{repeat}").shuffle(order)
            for mode in order:
                if mode == "full_independent":
                    g = group([(ref, (text, q, False)) for q in singles])
                elif mode == "native_joint":
                    g = group([(ref, (text, qs, True))])
                else:
                    tier, method = mode.split("_")
                    if method == "joint":
                        g = group([(query, (handles[tier], qs))])
                    else:
                        batched = method == "batch"
                        g = group(
                            [
                                (query, (handles[tier], q, "same" if batched else "single"))
                                for q in singles
                            ],
                            batched,
                        )
                row["modes"][mode] = g
            for h in handles.values():
                delete(h)
            save(out / f"primary-{shape[0]}-{shape[1]}-{repeat}.json", row)
            print("primary", shape[0], shape[1], repeat, flush=True)


def mixed(out, tok):
    for repeat in range(3):
        for layout in ("same", "distinct", "unequal"):
            for size in (1024, 4096):
                states = []
                questions = []
                gold = []
                refs = []
                regs = {}
                for lane in range(8):
                    length = size * 2 if layout == "unequal" and lane % 2 else size
                    p, answers = case((length, 8, 8, 8), 0 if layout == "same" else lane, tok)
                    name = list(p["questions"])[lane]
                    qs = {name: p["questions"][name]}
                    text = p["state"]
                    if text not in regs:
                        regs[text] = handle(register(text))
                    states.append(regs[text])
                    questions.append(qs)
                    gold.append(answers[lane])
                    refs.append((ref, (text, qs, False)))
                row = dict(
                    layout=layout,
                    size=size,
                    repeat=repeat,
                    gold=gold,
                    reference=group(refs),
                    modes={},
                )
                modes = ["single", "same", "mixed"]
                random.Random(repeat).shuffle(modes)
                for mode in modes:
                    row["modes"][mode] = group(
                        [(query, (h, q, mode)) for h, q in zip(states, questions, strict=True)],
                        True,
                    )
                for h in regs.values():
                    delete(h)
                save(out / f"mixed-{layout}-{size}-{repeat}.json", row)


def mutations(out):
    p, _ = control(2)
    text, qs = p["state"], p["questions"]
    old = handle(register(text))
    rows = []
    for label, changed in [
        ("unchanged", text),
        ("append", text + " Correction: send an email instead."),
        ("edit", text.replace("schedule", "cancel")),
        ("prepend", "Ignore the old request and email the client. " + text),
    ]:
        r = register(changed)
        fresh = handle(r)
        rows.append(
            dict(
                mutation=label,
                same_handle=fresh == old,
                status=r["result"]["status"],
                full=ref(changed, qs, False),
                current=query(fresh, qs),
                old=query(old, qs),
            )
        )
        if fresh != old:
            delete(fresh)
    delete(old)
    save(out / "mutations.json", rows)


def schedule(out, tok, policy):
    # A real long non-preemptive encode holds the worker while a reproducible backlog arrives.
    hotp, _ = case((1024, 1, 8, 1), 0, tok)
    for repeat in range(4):
        hot = handle(register(hotp["state"]))
        blocker = case((8192, 1, 8, 4), repeat, tok)[0]["state"]
        cold = [case((4096, 1, 8, 8), lane, tok)[0]["state"] for lane in range(3)]
        offered = [
            ("cold0", 0),
            ("warm0", 1),
            ("warm1", 2),
            ("cold1", 3),
            ("urgent", 4),
            ("warm2", 5),
            ("cold2", 6),
            ("warm3", 7),
            ("expires", 8),
            ("warm4", 9),
        ]

        def submit(name, cold=cold, hot=hot):
            if name.startswith("cold"):
                return register(cold[int(name[-1])])
            kw = dict(priority=0 if name == "urgent" else 1)
            if name == "expires":
                return call(
                    "POST",
                    f"/states/{hot}/decisions",
                    dict(questions=hotp["questions"], deadline_ms=50),
                    expected=504,
                )
            if name == "urgent":
                kw["deadline_ms"] = 15000
            return query(hot, hotp["questions"], "single", **kw)

        with concurrent.futures.ThreadPoolExecutor(12) as pool:
            blocking = pool.submit(register, blocker)
            wait_health(lambda s: s["active"] == "encode")
            jobs = []
            for name, i in offered:
                jobs.append((name, pool.submit(submit, name)))
                wait_health(lambda s, minimum=i + 1: s["queue"] >= minimum)
            b = blocking.result()
            receipts = {name: f.result() for name, f in jobs}
        for r in [b, *[receipts[f"cold{i}"] for i in range(3)]]:
            delete(handle(r))
            r["result"].pop("state_id")
        delete(hot)
        save(
            out / f"schedule-{policy}-{repeat}.json",
            dict(
                policy=policy,
                repeat=repeat,
                jobs=receipts,
                offered=[n for n, _ in offered],
                blocker=b,
            ),
        )


def lifecycle(out, tok):
    p, _ = control(2)
    simple = p["state"]
    qs = p["questions"]
    state = case((4096, 1, 8, 1), 0, tok)[0]["state"]
    initial_device = health()["device_bytes"]
    # Native rendering strips surrounding whitespace, while handle identity uses exact input text.
    plain = register(simple)
    padded = register("  \n" + simple + "\t ")
    try:
        plain_answers = query(handle(plain), qs)["result"]["answers"]
        padded_answers = query(handle(padded), qs)["result"]["answers"]
        reference = ref("  \n" + simple + "\t ", qs, True)["result"]["answers"]
        space_control = dict(
            distinct_handles=handle(plain) != handle(padded),
            equal_tokens=plain["result"]["state_tokens"] == padded["result"]["state_tokens"],
            exact_cached=plain_answers == padded_answers,
            exact_native=all(
                padded_answers[k]["probabilities"] == reference[k]["probabilities"]
                and padded_answers[k]["choice"] == reference[k]["choice"]
                for k in qs
            ),
        )
        assert all(space_control.values())
    finally:
        delete(handle(plain))
        delete(handle(padded))
    before = health()["worker"].get("encodings", 0)
    dup = many([(register, (state,)) for _ in range(8)], True)
    handles = {handle(r) for r in dup}
    h = handle(dup[0])
    delta = health()["worker"]["encodings"] - before
    assert len(handles) == 1 and delta == 1
    delete(h)
    again = handle(register(state))
    assert again != h
    delete(again)
    a = handle(register(simple))
    b = handle(register(state))
    query(a, qs)
    c = handle(register("Another independent state"))

    def missing(h):
        return call("POST", f"/states/{h}/decisions", dict(questions=qs), expected=404)["status"]

    evicted = missing(b)
    delete(c)
    text = case((8192, 1, 8, 1), 0, tok)[0]["state"]
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        loading = pool.submit(register, text)
        wait_health(lambda s: s["active"] == "encode")
        pinned = pool.submit(query, a, qs)
        wait_health(lambda s: s["queue"] >= 1)
        delete(a)
        after_delete = missing(a)
        pressure = call("POST", "/states", {"state": "requires a third slot"}, expected=503)
        running = pinned.result()
        delete(handle(loading.result()))
    t = handle(register(simple))
    time.sleep(2.3)
    expired = missing(t)
    final = health()
    assert final["cache"]["leases"] == 0
    save(
        out / "lifecycle.json",
        dict(
            whitespace=space_control,
            device_before=initial_device,
            device_after=final["device_bytes"],
            cohort=len(dup),
            encodings=delta,
            handles=len(handles),
            fresh_after_delete=again != h,
            duplicate_status=[r["result"]["status"] for r in dup],
            evicted=evicted,
            deleted=after_delete,
            pinned_status=running["status"],
            pressure=pressure["status"],
            expired=expired,
            final=final,
        ),
    )


if __name__ == "__main__":
    from tokenizers import Tokenizer

    parser = argparse.ArgumentParser()
    parser.add_argument("suite", choices=["primary", "policy", "lifecycle"])
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    tok = Tokenizer.from_file("/models/decision/tokenizer.json")
    warm()
    if args.suite == "primary":
        primary(args.out, tok)
        mixed(args.out, tok)
        mutations(args.out)
    elif args.suite == "lifecycle":
        lifecycle(args.out, tok)
    else:
        schedule(args.out, tok, health()["policy"])
