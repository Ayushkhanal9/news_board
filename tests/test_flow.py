"""The big picture: request shape, code-enforced rules, retries and drawing.
A fake client stands in for Anthropic, so nothing here calls the API."""
import json
import re
from types import SimpleNamespace

import httpx
import pytest

from app.pipeline.flow import (SYSTEM, FlowChannel, FlowError, FlowEvent, FlowPath, FlowPlan,
                               candidate_stories, destinations, validate, write_flow)
from app.pipeline.visuals.sankey import flow_svg
from app.settings import config

CFG = config()
DESTS = destinations(CFG)


def story(n, title, summary="", outlets=("BBC News",)):
    return {"title": title, "url": f"https://x/{n}", "summary": summary, "label": "World",
            "links": [{"name": o, "url": f"https://x/{n}/{i}"} for i, o in enumerate(outlets)],
            "outlets": list(outlets)}


STORIES = [
    story(1, "Nvidia CEO Huang resigns with immediate effect", "US lawmakers want to question him.",
          ("BBC News", "The Guardian")),
    story(2, "Iran offers to reopen Hormuz if fighting stops", "Oil traders watch the talks."),
    story(3, "US inflation runs hot in October", "Prices rose 0.4% in October."),
]
FACTS = [
    {"id": "BRENT", "short": "Brent $92.14", "sub": "Brent $92.14 · Nov 11",
     "text": "Brent oil: $92.14, +2.2% vs the previous reading (Wed Nov 11)"},
    {"id": "FED", "short": "Fed 3.75–4.00%", "sub": "Fed 3.75–4.00% · next Dec 9",
     "text": "US Fed policy rate 3.75–4.00%; next decision Dec 9"},
    {"id": "IXIC", "short": "Nasdaq +1.60%", "sub": "Nasdaq +1.60% · Nov 11",
     "text": "Nasdaq: 25,466.19, +1.60% vs the previous reading (Wed Nov 11)"},
]
DATA = {"date_long": "Friday, November 13, 2026", "five": STORIES, "regions": [], "stories": [], "facts": FACTS}


def plan(**changes):
    p = {
        "events": [FlowEvent(story=1, label="Nvidia CEO exit", detail="Huang resigns", tone="bad"),
                   FlowEvent(story=2, label="Iran war talks", detail="Hormuz still disrupted", tone="risk"),
                   FlowEvent(story=3, label="Hot US inflation", detail="Prices up 0.4%", tone="risk")],
        "channels": [FlowChannel(id="fed", label="Fed rate path", fact="FED"),
                     FlowChannel(id="chips", label="Chip stocks", fact="IXIC"),
                     FlowChannel(id="oil", label="Oil prices", fact="BRENT")],
        "paths": [FlowPath(story=1, channel="chips", lands="tech", weight=3,
                           why="A sudden exit at the biggest chipmaker makes investors doubt its roadmap and sell.", direction="down"),
                  FlowPath(story=2, channel="oil", lands="prices", weight=2,
                           why="Talks could reopen the strait, easing oil supply and, in time, prices at the pump.", direction="down"),
                  FlowPath(story=3, channel="fed", lands="loans", weight=2,
                           why="Hot inflation keeps the Fed from cutting, so mortgage and card rates stay high.", direction="up"),
                  FlowPath(story=3, channel="fed", lands="tech", weight=1,
                           why="Higher-for-longer rates lower what investors pay today for future tech profits.", direction="down")],
    }
    p.update(changes)
    return FlowPlan(**p)


def reply(parsed, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, parsed_output=parsed, model="claude-opus-5-5",
                           usage=SimpleNamespace(input_tokens=1200, output_tokens=300))


class FakeLLM:
    """Records each request; returns queued replies (or calls a function of the prompt)."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        r = self.replies.pop(0)
        if callable(r):
            return r(kwargs["messages"][0]["content"])
        if isinstance(r, Exception):
            raise r
        return r


def test_request_shape():
    llm = FakeLLM(reply(plan()))
    flow, note = write_flow(DATA, CFG, client=llm)
    assert note is None and flow["model"] == "claude-opus-5-5"
    req = llm.calls[0]
    assert req["model"] == CFG["llm"]["claude_model"]
    assert req["output_format"] is FlowPlan
    assert req["output_config"] == {"effort": CFG["llm"]["effort"]}
    assert req["fallbacks"] == "default" and req["betas"] == ["server-side-fallback-2026-07-01"]
    assert req["system"] == SYSTEM
    prompt = req["messages"][0]["content"]
    assert "1. [World] Nvidia CEO Huang resigns" in prompt
    assert "BRENT | Brent oil: $92.14" in prompt
    assert "tech | Your tech stocks (NVDA, GOOGL, META, AMZN, AMPX)" in prompt


def test_plan_resolves_in_display_order_with_figures_from_facts():
    flow = validate(plan(), STORIES, FACTS, DESTS)
    assert [e["label"] for e in flow["events"]] == ["Nvidia CEO exit", "Iran war talks", "Hot US inflation"]
    assert [c["id"] for c in flow["channels"]] == ["chips", "oil", "fed"]  # by first story feeding them
    assert [d["id"] for d in flow["destinations"]] == ["tech", "prices", "loans"]
    assert flow["channels"][1]["sub"] == "Brent $92.14 · Nov 11"
    assert flow["rows"][0] == "Nvidia CEO exit → Chip stocks → Your tech stocks (major)"


def test_a_number_must_come_from_a_story_or_fact():
    with pytest.raises(FlowError, match="number 95"):
        validate(plan(channels=[FlowChannel(id="fed", label="Fed rate path", fact="FED"),
                                FlowChannel(id="chips", label="Chip stocks", fact="IXIC"),
                                FlowChannel(id="oil", label="Oil at 95", fact="BRENT")]), STORIES, FACTS, DESTS)
    validate(plan(), STORIES, FACTS, DESTS)  # "Prices up 0.4%" is fine: story 3 says 0.4%


@pytest.mark.parametrize("change, message", [
    ({"paths": [FlowPath(story=1, channel="chips", lands="moon", weight=3)]}, "not a destination"),
    ({"channels": [FlowChannel(id="chips", label="Chip stocks", fact="GOLD")]}, "not in <facts>"),
    ({"events": [FlowEvent(story=9, label="Nothing", detail="Nothing", tone="neutral")]}, "not in <stories>"),
    ({"events": [FlowEvent(story=1, label="A very long label that keeps going", detail="x", tone="bad"),
                 FlowEvent(story=2, label="Iran war talks", detail="y", tone="risk")]}, "longer than 26"),
])
def test_rule_breaks_are_caught(change, message):
    with pytest.raises(FlowError, match=message):
        validate(plan(**change), STORIES, FACTS, DESTS)


def test_a_failed_plan_is_retried_once_with_the_failures_listed():
    bad = plan(paths=[FlowPath(story=1, channel="chips", lands="moon", weight=3)])
    llm = FakeLLM(reply(bad), reply(plan()))
    flow, note = write_flow(DATA, CFG, client=llm)
    assert note is None and flow["usage"] == {"input_tokens": 2400, "output_tokens": 600}
    assert "failed these checks" in llm.calls[1]["messages"][0]["content"]
    assert "'moon'" in llm.calls[1]["messages"][0]["content"]


def test_two_failures_leave_the_section_undrawn():
    bad = plan(paths=[FlowPath(story=1, channel="chips", lands="moon", weight=3)])
    flow, note = write_flow(DATA, CFG, client=FakeLLM(reply(bad), reply(bad)))
    assert flow is None and note.startswith("Big picture failed its checks")


def test_a_refusal_is_reported_not_drawn():
    flow, note = write_flow(DATA, CFG, client=FakeLLM(reply(None, stop="refusal")))
    assert flow is None and "declined" in note


CLI_CFG = {**CFG, "llm": {**CFG["llm"], "backend": "cli"}}


def test_without_a_deepseek_key_it_says_where_to_put_it():
    flow, note = write_flow(DATA, CFG)
    assert flow is None and "DEEPSEEK_API_KEY" in note and "~/Data/Repos/.env" in note


def test_without_claude_code_it_says_how_to_switch_on():
    flow, note = write_flow(DATA, CLI_CFG)
    assert flow is None and "install Claude Code" in note


def test_api_backend_without_a_key_says_so():
    cfg = {**CFG, "llm": {**CFG["llm"], "backend": "api"}}
    flow, note = write_flow(DATA, cfg)
    assert flow is None and "ANTHROPIC_API_KEY" in note


# ---- claude -p backend ---------------------------------------------------------

def cli_output(structured=None, result="", is_error=False, subtype="success", code=0):
    body = {"type": "result", "subtype": subtype, "is_error": is_error, "result": result,
            "usage": {"input_tokens": 900, "cache_read_input_tokens": 300, "output_tokens": 250},
            "modelUsage": {"claude-opus-5-5": {}}}
    if structured is not None:
        body["structured_output"] = structured
    return SimpleNamespace(returncode=code, stdout=json.dumps(body), stderr="")


class FakeRunner:
    def __init__(self, *outputs):
        self.outputs, self.calls = list(outputs), []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        return self.outputs.pop(0)


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.setattr("app.pipeline.flow.find_cli", lambda path="claude": "/fake/bin/claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-reach-claude")


def test_cli_runs_headless_on_the_subscription(cli):
    runner = FakeRunner(cli_output(plan().model_dump()))
    flow, note = write_flow(DATA, CLI_CFG, runner=runner)
    assert note is None
    assert flow["model"] == "claude-opus-5-5 via claude -p"
    assert flow["usage"] == {"input_tokens": 1200, "output_tokens": 250}
    cmd, kw = runner.calls[0]
    assert cmd[:2] == ["/fake/bin/claude", "-p"]
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert json.loads(cmd[cmd.index("--json-schema") + 1])["title"] == "FlowPlan"
    assert cmd[cmd.index("--model") + 1] == CFG["llm"]["claude_model"]
    assert cmd[cmd.index("--system-prompt") + 1] == SYSTEM
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "<stories>" in kw["input"]                     # the prompt goes in on stdin
    assert "ANTHROPIC_API_KEY" not in kw["env"]           # never bills the API


def test_cli_answer_in_text_is_accepted(cli):
    text = "```json\n" + json.dumps(plan().model_dump()) + "\n```"
    flow, note = write_flow(DATA, CLI_CFG, runner=FakeRunner(cli_output(result=text)))
    assert note is None and len(flow["events"]) == 3


def test_cli_bad_shape_is_retried(cli):
    runner = FakeRunner(cli_output(result="not json"), cli_output(plan().model_dump()))
    flow, note = write_flow(DATA, CLI_CFG, runner=runner)
    assert note is None and "not JSON in the required shape" in runner.calls[1][1]["input"]


@pytest.mark.parametrize("message, expected", [
    ("Invalid API key · Please run /login", "log in to Claude Code"),
    ("Claude usage limit reached", "usage limit"),
])
def test_cli_errors_explain_themselves(cli, message, expected):
    out = cli_output(result=message, is_error=True, code=1)
    flow, note = write_flow(DATA, CLI_CFG, runner=FakeRunner(out))
    assert flow is None and expected in note


def test_candidates_put_the_five_first_and_dedupe():
    data = {"five": STORIES[:1], "regions": [{"story": STORIES[1], "more": [STORIES[0]]}], "stories": STORIES}
    assert [s["url"] for s in candidate_stories(data)] == ["https://x/1", "https://x/2", "https://x/3"]


def test_sankey_widths_follow_weights_and_colors_follow_tone():
    svg = flow_svg(validate(plan(), STORIES, FACTS, DESTS))
    heights = re.findall(r'<rect x="215" y="[^"]+" width="12" height="(\d+)"', svg)
    assert heights == ["51", "34", "51"]  # 3, 2 and 3 weight units of 17px
    assert svg.count("<path") == 3 + 4    # 3 story->channel ribbons, 4 channel->destination ribbons
    assert "var(--down)" in svg and "var(--warn)" in svg
    assert "Fed 3.75–4.00% · next Dec 9" in svg
    assert 'aria-label="Flow diagram. Nvidia CEO exit moves Chip stocks, landing on Your tech stocks' in svg
    assert flow_svg(None) == ""


# ---- DeepSeek backend (default) -----------------------------------------------

@pytest.fixture
def deepseek(monkeypatch):
    monkeypatch.setattr("app.pipeline.flow.deepseek_key", lambda llm: "sk-test-deepseek")


def deepseek_http(*replies):
    """An httpx client whose transport answers with the queued (status, body) replies."""
    seen = []

    def handler(request):
        seen.append(request)
        status, body = replies[len(seen) - 1]
        return httpx.Response(status, json=body)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.seen = seen
    return client


def ds_ok(content, finish="stop"):
    return 200, {"model": "deepseek-v4-pro", "usage": {"prompt_tokens": 1500, "completion_tokens": 800},
                 "choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": content,
                                                                   "reasoning_content": "..."}}]}


def test_deepseek_is_the_default_and_uses_pro_with_json_mode(deepseek):
    http = deepseek_http(ds_ok(json.dumps(plan().model_dump())))
    flow, note = write_flow(DATA, CFG, http=http)
    assert note is None and flow["model"] == "deepseek-v4-pro"  # the mock reply's model
    assert flow["usage"] == {"input_tokens": 1500, "output_tokens": 800}
    req = http.seen[0]
    assert str(req.url) == "https://api.deepseek.com/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-test-deepseek"
    body = json.loads(req.content)
    assert body["model"] == "deepseek-flash" and body["response_format"] == {"type": "json_object"}
    assert body["max_tokens"] >= 8000                       # room for reasoning before the JSON
    assert body["messages"][0]["content"].startswith(SYSTEM) and "JSON Schema" in body["messages"][0]["content"]
    assert "<stories>" in body["messages"][1]["content"]


def test_deepseek_cut_off_answer_is_retried(deepseek):
    http = deepseek_http(ds_ok("", finish="length"), ds_ok(json.dumps(plan().model_dump())))
    flow, note = write_flow(DATA, CFG, http=http)
    assert note is None and "cut off" in json.loads(http.seen[1].content)["messages"][1]["content"]


@pytest.mark.parametrize("status, expected", [(401, "key was rejected"), (402, "balance is empty"),
                                              (429, "rate limit"), (503, "API error 503")])
def test_deepseek_errors_explain_themselves(deepseek, status, expected):
    http = deepseek_http(*[(status, {"error": {"message": "x"}})] * 3)
    flow, note = write_flow(DATA, CFG, http=http)
    assert flow is None and expected in note
    assert len(http.seen) == (3 if status in (429, 503) else 1)   # busy or failing servers get two retries


def test_a_dropped_deepseek_connection_is_retried(deepseek):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            raise httpx.ReadError("connection dropped while the Mac slept")
        status, body = ds_ok(json.dumps(plan().model_dump()))
        return httpx.Response(status, json=body)
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        flow, note = write_flow(DATA, CFG, http=http)
    assert note is None and flow is not None and len(calls) == 3


def test_deepseek_gives_up_after_the_retries(deepseek):
    def handler(request):
        raise httpx.ConnectError("offline")
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        flow, note = write_flow(DATA, CFG, http=http)
    assert flow is None and "could not reach the DeepSeek API" in note


def test_a_copied_fact_line_is_trimmed_to_its_id():
    p = plan(channels=[FlowChannel(id="fed", label="Fed rate path", fact="FED | US Fed policy rate 3.75–4.00%"),
                       FlowChannel(id="chips", label="Chip stocks", fact="IXIC"),
                       FlowChannel(id="oil", label="Oil prices", fact="BRENT")])
    flow = validate(p, STORIES, FACTS, DESTS)
    assert next(c for c in flow["channels"] if c["id"] == "fed")["fact"] == "FED"
    with pytest.raises(FlowError, match="not in <facts>"):
        validate(plan(channels=[FlowChannel(id="chips", label="Chip stocks", fact="GOLD | Gold $4,000")]),
                 STORIES, FACTS, DESTS)


def _paths(*lands, why="Higher costs feed through to what households and firms pay over the coming months."):
    return [FlowPath(story=i % 3 + 1, channel=["chips", "oil", "fed"][i % 3], lands=d, weight=2, why=why)
            for i, d in enumerate(lands)]


@pytest.mark.parametrize("paths, expected", [
    (_paths("tech", "funds", "tech"), "at least 3 different destinations"),
    (_paths("tech", "funds", "loans"), "2 of 3 paths land"),
    (_paths("tech", "prices", "loans"), None),
    (_paths("tech", "prices", "loans", why="Too short."), "has 2 words"),
    (_paths("tech", "prices", "loans", why="Prices could rise 15% as shipping costs climb for every importer."), "number 15"),
])
def test_the_diagram_must_reach_past_stocks_and_explain_each_path(paths, expected):
    if expected is None:
        assert len(validate(plan(paths=paths), STORIES, FACTS, DESTS)["how"]) == 3
    else:
        with pytest.raises(FlowError, match=expected):
            validate(plan(paths=paths), STORIES, FACTS, DESTS)


def test_a_channel_may_not_repeat_its_story():
    p = plan(channels=[FlowChannel(id="fed", label="Fed rate path", fact="FED"),
                       FlowChannel(id="chips", label="Nvidia CEO exit", fact="IXIC"),
                       FlowChannel(id="oil", label="Oil prices", fact="BRENT")])
    with pytest.raises(FlowError, match="repeats a story label"):
        validate(p, STORIES, FACTS, DESTS)


def test_a_channel_may_not_restate_a_destination():
    p = plan(channels=[FlowChannel(id="fed", label="Fed rate path", fact="FED"),
                       FlowChannel(id="chips", label="Tech stocks", fact="IXIC"),
                       FlowChannel(id="oil", label="Oil prices", fact="BRENT")])
    with pytest.raises(FlowError, match="restates a destination"):
        validate(p, STORIES, FACTS, DESTS)


def test_how_it_moves_is_listed_under_the_diagram():
    flow = validate(plan(), STORIES, FACTS, DESTS)
    assert flow["how"][0] == {"event": "Nvidia CEO exit", "tone": "bad", "channel": "Chip stocks",
                              "lands": "Your tech stocks", "direction": "down", "effect": "bad",
                              "why": "A sudden exit at the biggest chipmaker makes investors doubt its roadmap and sell."}


def test_each_destination_gets_a_direction_and_a_good_or_bad_badge():
    flow = validate(plan(), STORIES, FACTS, DESTS)
    by = {d["id"]: (d["direction"], d["effect"]) for d in flow["destinations"]}
    assert by == {"tech": ("down", "bad"),        # stocks falling hurts
                  "prices": ("down", "good"),     # pump prices falling helps
                  "loans": ("up", "bad")}         # borrowing costs rising hurts
    svg = flow_svg(flow)
    assert svg.count('class="badge"') == 3
    assert "Gas and grocery prices: down, good for you" in svg and "fill:var(--up)" in svg
    mixed = plan(paths=[*plan().paths[:3], FlowPath(story=1, channel="chips", lands="loans", weight=2, direction="down",
                                                     why="A chip selloff pulls money into bonds, nudging loan rates lower.")])
    loans = next(d for d in validate(mixed, STORIES, FACTS, DESTS)["destinations"] if d["id"] == "loans")
    assert (loans["direction"], loans["effect"]) == ("unclear", "mixed")   # +2 and -2 cancel
