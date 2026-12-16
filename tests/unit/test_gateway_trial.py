import asyncio
import json
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def replay(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("benchmarks").resolve()))
    import gateway_trial

    return gateway_trial


def test_paired_workloads(replay):
    samples = replay.cases()
    assert len(samples) == len({c["name"] for c in samples}) == 48
    assert len({c["state"] for c in samples}) == 14
    for case in samples:
        _, native = replay.prepare("native", case, {})
        assert replay.fingerprint(native) == case["digest"]
        path, query = replay.prepare("state", case, {case["state"]: "local"})
        assert path == "/states/local/decisions" and query["questions"] == native["questions"]
        _, chat = replay.prepare("chat", case, {})
        content = chat["messages"][0]["content"]
        assert case["state"] in content and case["question"]["instructions"] in content
        assert "<|im_" not in content
        assert chat["stream"] and chat["temperature"] == 0


def test_all_routes_including_partial_streams(replay):
    case = replay.cases()[0]
    choice = case["acceptable"][0]
    keys = list(case["question"]["criteria"])
    answer = dict(choice=choice, probabilities={k: float(k == choice) for k in keys})
    content = json.dumps(dict(choices=[dict(delta=dict(content=replay.CODES[keys.index(choice)]))]))
    streams = iter(["data: [DONE]\n\n", ""])

    def respond(request):
        match request.url.path:
            case "/states":
                return httpx.Response(200, json=dict(status="encoded", state_id="private"))
            case "/states/private":
                return httpx.Response(200, json=dict(released=True))
            case "/v1/chat/completions":
                return httpx.Response(200, text=f"data: {content}\n\n" + next(streams))
            case "/states/private/decisions" | "/v1/systemone":
                return httpx.Response(200, json=dict(answers=dict(action=answer)))
            case _:
                raise AssertionError(request.url.path)

    async def run():
        async with httpx.AsyncClient(
            base_url="http://local", transport=httpx.MockTransport(respond)
        ) as client:
            for engine in replay.PORTS:
                data = await replay.trial(client, engine, [case], 1)
                assert data["rows"][0]["correct"]
                assert "private" not in json.dumps(data)
                assert len(data["cold"]) == len(data["delete_ms"]) == int(engine == "state")
            partial = await replay.trial(client, "chat", [case], 1)
            assert not partial["rows"][0]["correct"]

    asyncio.run(run())


def test_refusals_lateness_and_cold_registration_remain_visible(replay):
    from gateway_report import paired, summarize

    def record(*rows):
        return dict(rows=rows, seconds=2, cold=[{"ms": 1000}], delete_ms=[8])

    hit = dict(
        status=200,
        done=True,
        deadline_ms=500,
        ms=500,
        correct=True,
        request="a",
        choice="ok",
        probabilities=[0.9, 0.1],
    )
    late = dict(hit, ms=501)
    rejected = dict(hit, status=429, done=False, correct=False, choice=None, ms=1)
    timed_out = dict(rejected, status=504)
    result = summarize([record(hit, late, rejected, timed_out)])
    assert result["correct_on_time_pct"] == 25 and result["correct"] == 2
    assert result["rejected_pct"] == 25 and result["http504"] == 1
    assert result["goodput"] == 0.5 and result["including_setup_per_s"] == 1 / 3
    change = paired([(record(hit, hit), record(dict(late, probabilities=[0.8, 0.2]), rejected))])
    assert change["pairs"] == change["delta_p50_ms"] == change["changed_vectors"] == 1
    assert change["max_abs_difference"] == pytest.approx(0.1)
    with pytest.raises(ValueError, match="Unmatched payload"):
        paired([(record(hit), record(dict(hit, request="b")))])


def test_reduce_rejects_missing_or_unmatched_offers(replay, tmp_path):
    import csv

    from gateway_report import reduce

    samples = replay.cases()
    for engine in replay.PORTS:
        rows = []
        for c in samples:
            keys = list(c["question"]["criteria"])
            winner = c["acceptable"][0]
            _, payload = replay.prepare(engine, c, {c["state"]: "fake"})
            r = dict(
                request=replay.fingerprint(payload),
                digest=c["digest"],
                name=c["name"],
                status=200,
                ms=25,
                deadline_ms=c["deadline"],
                choice=winner,
                done=True,
                correct=True,
            )
            if engine == "chat":
                r.update(ttft_ms=12, output="same")
            else:
                r.update(probabilities=[float(k == winner) for k in keys])
            rows.append(r)
        states = dict.fromkeys(c["state"] for c in samples) if engine == "state" else {}
        cold = [dict(state=replay.fingerprint(state), ms=2) for state in states]
        lines = [dict(warmup=route) for route in replay.ORDERS[0]]
        for width in replay.WIDTHS:
            for repeat, order in enumerate(replay.ORDERS):
                for route in order:
                    lines.append(
                        dict(
                            engine=engine,
                            route=route,
                            repeat=repeat,
                            width=width,
                            cold=cold,
                            delete_ms=[5] * len(cold),
                            rows=rows,
                            cache=dict(entries=0, leases=0),
                            seconds=2,
                        )
                    )
        path = tmp_path / f"{engine}.jsonl"
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))

    reduce(tmp_path, tmp_path)
    with (tmp_path / "summary.csv").open() as f:
        summaries = list(csv.DictReader(f))
    assert len(summaries) == 18 and all(s["correct_on_time"] == "96" for s in summaries)
    with (tmp_path / "classes.csv").open() as f:
        assert sum(int(r["offered"]) for r in csv.DictReader(f)) == 1728
    with (tmp_path / "repeatability.csv").open() as f:
        assert sum(int(r["pairs"]) for r in csv.DictReader(f)) == 864
    data = path.read_text().splitlines()
    record = json.loads(data[-1])
    record["rows"][0]["request"] = "different"
    path.write_text("\n".join([*data[:-1], json.dumps(record)]))
    with pytest.raises(ValueError, match="Payload mismatch"):
        reduce(tmp_path, tmp_path)
    path.write_text("\n".join(data[:-1]))
    with pytest.raises(ValueError, match="shorter"):
        reduce(tmp_path, tmp_path)
