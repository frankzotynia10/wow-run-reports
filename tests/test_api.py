"""The Claude API: the real library talks to a small server on this computer. No key and no internet needed."""
import contextlib
import http.server
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

from wow_run_reports import api, cli, config, discord, process, writer
from tests.test_report import RULES, Report, good

try:
    import anthropic
except ImportError:
    anthropic = None

KEY = "sk-ant-api03-very-secret-very-secret-0123456789"
USAGE = {"input_tokens": 100, "cache_creation_input_tokens": 20000, "cache_read_input_tokens": 0, "output_tokens": 1}


def answer(text, stop="end_turn", usage=USAGE, out=3000, model="claude-opus-5-6"):
    """The events of one streamed answer, with a thinking block first like the real thing."""
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None,
               "stop_sequence": None, "usage": usage}
    events = [("message_start", {"message": message}),
              ("content_block_start", {"index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
              ("content_block_delta", {"index": 0, "delta": {"type": "signature_delta", "signature": "abc"}}),
              ("content_block_stop", {"index": 0}),
              ("content_block_start", {"index": 1, "content_block": {"type": "text", "text": ""}})]
    events += [("content_block_delta", {"index": 1, "delta": {"type": "text_delta", "text": text[i:i + 400]}})
               for i in range(0, len(text), 400)]
    return events + [("content_block_stop", {"index": 1}),
                     ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": out}}),
                     ("message_stop", {})]


def error(status, kind, code=None, text="secret details"):
    return status, {"type": "error", "error": {"type": kind, "message": text, **({"details": {"error_code": code}} if code else {})}}


class Server:
    """Gives the prepared replies one after the other; the last one stays. A reply is a list of events, an error, or a function."""

    def __init__(self, test):
        self.replies, self.requests = [], []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.reply(body)

            def do_GET(self): self.reply(None)

            def reply(self, body):
                outer.requests.append((self.path, dict(self.headers), body))
                r = outer.replies.pop(0) if len(outer.replies) > 1 else outer.replies[0]
                if callable(r):
                    r = r()
                if isinstance(r, tuple):
                    data = json.dumps(r[1]).encode()
                    self.send_response(r[0])
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                with contextlib.suppress(OSError):
                    for name, data in r:
                        if name == "wait":
                            self.wfile.write(b"event: ping\ndata: {\"type\": \"ping\"}\n\n")
                            self.wfile.flush()
                            time.sleep(data)
                            continue
                        self.wfile.write(f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode())
                        self.wfile.flush()
                self.close_connection = True

            def log_message(self, *a): pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)
        for name, value in (("URL", f"http://127.0.0.1:{self.server.server_port}"), ("RETRIES", 0), ("LOOK", 0.02)):
            p = mock.patch.object(api, name, value)
            p.start()
            test.addCleanup(p.stop)

    @property
    def bodies(self): return [body for _, _, body in self.requests if body]


@unittest.skipUnless(anthropic, "needs the anthropic package")
class Asking(unittest.TestCase):
    def setUp(self):
        self.server, self.usage = Server(self), api.Usage()

    def ask(self, *replies, name="", seconds=20, cancelled=lambda: False, parts=("SAME", "REST")):
        self.server.replies = list(replies)
        return api.ask(parts, KEY, name, writer.SCHEMA, "SYSTEM", seconds, self.usage, cancelled)

    def trouble(self, *replies, **more):
        with self.assertRaises(api.Trouble) as e:
            self.ask(*replies, **more)
        self.assertNotIn("secret", str(e.exception) + repr(e.exception))
        return e.exception.kind

    def test_an_answer(self):
        self.assertEqual(self.ask(answer('{"a": 1}')), {"a": 1})
        path, headers, body = self.server.requests[0]
        self.assertTrue(path.startswith("/v1/messages"), path)
        self.assertIn(KEY, headers.get("Authorization", "") + headers.get("X-Api-Key", ""))
        self.assertEqual((body["model"], body["system"], body["output_config"]["effort"]), ("claude-opus-5-6", "SYSTEM", "medium"))
        self.assertEqual(body["output_config"]["format"], {"type": "json_schema", "schema": writer.SCHEMA})
        self.assertEqual(body["messages"], [{"role": "user", "content": [
            {"type": "text", "text": "SAME", "cache_control": {"type": "ephemeral"}}, {"type": "text", "text": "REST"}]}])
        self.assertEqual(body["fallbacks"], "default")
        for word in ("thinking", "temperature", "top_p", "top_k", "tools", "tool_choice", "output_format"):
            self.assertNotIn(word, body)

    def test_the_cost(self):
        self.ask(answer("{}"))
        self.ask(answer("{}", usage={**USAGE, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 20000}))
        # 200 x $4 + 20,000 x $5 + 20,000 x $0.20 + 6,000 x $20, for a million each
        self.assertAlmostEqual(self.usage.dollars, 0.0008 + 0.1 + 0.004 + 0.12)
        self.assertEqual(str(self.usage), "claude-opus-5-6, 2 calls, 40,200 tokens in (20,000 from the cache), 6,000 out, about $0.225")
        self.ask(answer("{}", model="claude-new-1"), name="claude-new-1")
        self.assertIn("unknown cost", str(self.usage))

    def test_the_cost_when_another_model_took_over(self):
        for model, price in (("claude-opus-5", 5 + 25 + .5 + 6.25), ("claude-opus-4-8", 5 + 25 + .5 + 6.25), ("claude-sonnet-5", 2 + 10 + .2 + 2.5),
                             ("claude-opus-5-5", 4 + 20 + .2 + 5), ("claude-opus-5-5-20300101", 4 + 20 + .2 + 5)):
            usage = api.Usage()
            usage.add(model, mock.Mock(input_tokens=10 ** 6, output_tokens=10 ** 6, cache_read_input_tokens=10 ** 6, cache_creation_input_tokens=10 ** 6))
            self.assertAlmostEqual(usage.dollars, price, msg=model)
        usage.add("claude-opus-5-9", mock.Mock(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0))
        self.assertFalse(usage.priced)    # not the price of claude-opus-5

    def test_what_a_failed_answer_cost_counts_too(self):
        self.trouble(answer('{"a"', "max_tokens"))
        self.assertEqual((self.usage.calls, self.usage.out), (1, 3000))

    def test_names_of_models(self):
        for name, sent in (("opus", "claude-opus-5-6"), ("Sonnet", "claude-sonnet-5-6"), ("haiku", "claude-haiku-5-5"), ("opus[1m]", "claude-opus-5-6"),
                           ("claude-opus-4-8", "claude-opus-4-8")):
            self.server.requests.clear()
            self.ask(answer("{}"), name=name)
            self.assertEqual(self.server.bodies[0]["model"], sent)
        self.assertNotIn("fallbacks", self.server.bodies[0])
        self.ask(answer("{}"), name="claude-old-1")
        self.assertNotIn("effort", self.server.bodies[-1]["output_config"])    # an older model may not know it
        self.ask(answer("{}"), name="haiku")
        self.assertNotIn("fallbacks", self.server.bodies[-1])

    def test_errors(self):
        for reply, kind in ((error(401, "authentication_error"), "key"), (error(403, "permission_error"), "key"),
                            (error(402, "billing_error"), "credit"), (error(429, "rate_limit_error"), "limit"),
                            (error(429, "rate_limit_error", "enforced_spend_limit_reached"), "credit"),
                            (error(404, "not_found_error"), "model"), (error(400, "invalid_request_error"), "request"),
                            (error(413, "request_too_large"), "request"), (error(500, "api_error"), "down"),
                            (error(504, "timeout_error"), "down"), (error(529, "overloaded_error"), "down")):
            with self.subTest(reply[1]["error"]["type"]):
                self.assertEqual(self.trouble(reply), kind)

    def test_out_of_money_without_a_code_for_it(self):
        for status, text, kind in (
                (400, "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing. secret", "credit"),
                (400, "You have reached your specified API usage limits. You will regain access on 2030-01-01. secret", "credit"),
                (403, "This workspace has reached its spend limit. secret", "credit"), (429, "Monthly spending limit reached. secret", "credit"),
                (429, "This would exceed your rate limit, see usage limits in the billing docs. secret", "limit"),
                (400, "messages: text is too long. secret", "request"), (500, "billing. secret", "down")):
            with self.subTest(text):
                self.assertEqual(self.trouble(error(status, {429: "rate_limit_error", 500: "api_error"}.get(status, "invalid_request_error"), text=text)), kind)

    def test_an_error_halfway(self):
        start = answer("{}")[:6]
        for what, kind in (("overloaded_error", "down"), ("billing_error", "credit")):
            self.assertEqual(self.trouble(start + [("error", {"error": {"type": what, "message": "secret"}})]), kind)
        self.assertEqual(self.trouble(start), "down")    # the connection just ended

    def test_answers_that_cannot_be_used(self):
        for stop, kind in (("refusal", "refused"), ("max_tokens", "cut"), ("schema_enforcement_failed", "schema")):
            self.assertEqual(self.trouble(answer("{}", stop)), kind)
        self.assertIsNone(self.ask(answer('{"a": ')))    # counts as a failed check
        self.assertIsNone(self.ask(answer("")))

    def test_the_library_tries_again(self):
        with mock.patch.object(api, "RETRIES", 1), mock.patch("time.sleep"):
            self.assertEqual(self.ask(error(529, "overloaded_error"), answer('{"a": 1}')), {"a": 1})

    def test_an_account_without_the_beta(self):
        self.assertEqual(self.ask(error(400, "invalid_request_error"), answer('{"a": 1}')), {"a": 1})
        self.assertEqual(["fallbacks" in b for b in self.server.bodies], [True, False])

    def test_no_connection(self):
        with mock.patch.object(api, "URL", "http://127.0.0.1:1"):
            self.assertEqual(self.trouble(answer("{}")), "down")

    def test_it_can_be_cut_short(self):
        began, slow = time.monotonic(), answer("{}")[:3] + [("wait", 0.2)] * 100
        with self.assertRaises(process.Interrupted):
            self.ask(slow, cancelled=lambda: time.monotonic() - began > 0.3)
        with mock.patch.object(process, "interrupted", lambda: True), self.assertRaises(process.Interrupted):
            self.ask(slow)
        self.assertEqual(self.trouble(slow, seconds=0.3), "down")
        self.assertLess(time.monotonic() - began, 10)
        self.assertGreaterEqual(self.usage.calls, 2)

    def test_settings_for_other_programs_are_ignored(self):
        """Another key or address on this computer must not be used, and must not get ours."""
        other = {"ANTHROPIC_API_KEY": "sk-ant-api03-stranger", "ANTHROPIC_AUTH_TOKEN": "stranger", "ANTHROPIC_BASE_URL": "http://127.0.0.1:1",
                 "ANTHROPIC_PROFILE": "stranger", "ANTHROPIC_CUSTOM_HEADERS": "Authorization: Bearer stranger\nX-Api-Key: stranger"}
        with mock.patch.dict(os.environ, other):
            self.assertEqual(self.ask(answer('{"a": 1}')), {"a": 1})
        headers = self.server.requests[0][1]
        self.assertIn(KEY, str(headers))
        self.assertNotIn("stranger", str(headers))

    def test_checking_the_key(self):
        self.server.replies = [(200, {"type": "model", "id": "claude-opus-5-6", "display_name": "x", "created_at": "2026-12-01T00:00:00Z"})]
        api.check_key(KEY, "opus")
        self.assertTrue(self.server.requests[0][0].startswith("/v1/models/claude-opus-5-6"))
        for reply, kind in ((error(401, "authentication_error"), "key"), (error(404, "not_found_error"), "model")):
            self.server.replies = [reply]
            with self.assertRaises(api.Trouble) as e:
                api.check_key(KEY, "")
            self.assertEqual(e.exception.kind, kind)

    def test_everything_is_there(self): self.assertEqual(api.self_check(), anthropic.__version__)


class Keys(unittest.TestCase):
    def test_shape(self):
        self.assertTrue(api.is_key(KEY))
        for text in ("", "sk-ant-oat01-this-is-the-token-of-a-login-0000", "sk-ant-admin01-0000000000000000000000", "hello", KEY + " x", KEY + "\n"):
            self.assertFalse(api.is_key(text), text)

    def test_without_the_package(self):
        with mock.patch.dict(sys.modules, {"anthropic": None}), self.assertRaises(api.Trouble) as e:
            api.ask(("a", "b"), KEY, "", {}, "", 1, api.Usage())
        self.assertEqual(e.exception.kind, "setup")

    def test_never_in_a_log(self):
        self.assertEqual(discord.redact(f"x {KEY} y"), "x [secret] y")


@unittest.skipUnless(anthropic, "needs the anthropic package")
class WhichWay(Report):
    """Reports use the Claude Code login, with the API key as a backup. What people ask in Discord only ever uses the key."""

    SAID = {"signedout": b'{"is_error": true, "result": "Please run /login"}',
            "used": b'{"is_error": true, "api_error_status": 429, "result": "Session limit"}',
            "": b'{"is_error": true, "result": "Overloaded"}'}
    API = {"key": error(401, "authentication_error"), "credit": error(402, "billing_error"), "limit": error(429, "rate_limit_error"),
           "model": error(404, "not_found_error"), "request": error(400, "invalid_request_error"), "down": error(529, "overloaded_error"),
           "refused": answer("{}", "refusal"), "cut": answer("{}", "max_tokens"), "schema": answer("{}", "schema_enforcement_failed")}

    def setUp(self):
        super().setUp()
        self.server, self.code = Server(self), []
        self.config = {"claude_api_key": KEY}
        self.login, self.answer = "ok", good()

        def run(args, timeout, text=b"", cwd=None, env=None):
            self.code.append(args)
            if self.login == "ok":
                return 0, json.dumps({"structured_output": self.answer}).encode(), b""
            return 1, self.SAID[self.login], b""
        for target, name, value in ((writer.process, "run", run),
                                    (writer, "find_claude", lambda configured="": None if self.login == "missing" else "/x/claude")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def write(self, claude): return writer.write(self.facts, RULES, None, self.config, claude)

    def test_every_combination(self):
        """who asks, is there a key, does the login work -> what it is written with, or None"""
        broken = ("missing", "signedout", "used")
        table = {("app", key, "ok"): "login" for key in (KEY, "")}
        table.update({("app", KEY, login): "key" for login in broken})
        table.update({("app", "", login): None for login in broken})
        table.update({("app", key, ""): None for key in (KEY, "")})    # Claude is down: nothing is wrong with the login
        table.update({("discord", KEY, login): "key" for login in ("ok", "", *broken)})
        table.update({("discord", "", login): None for login in ("ok", "", *broken)})
        self.assertEqual(len(table), 20)
        for (by, key, self.login), way in table.items():
            with self.subTest(by=by, key=bool(key), login=self.login):
                self.config = {"claude_api_key": key}
                self.code.clear()
                self.server.requests.clear()
                self.server.replies = [answer(json.dumps(good()))]
                claude = writer.Claude(by)
                if way:
                    self.write(claude)
                else:
                    self.assertRaises(writer.WriterError, self.write, claude)
                self.assertEqual(claude.way, way)
                self.assertEqual(bool(self.server.requests), way == "key")
                self.assertEqual(len(self.code), int(by == "app" and self.login != "missing"))
                self.assertEqual(claude.trouble and claude.trouble.kind, self.login if by == "app" and way == "key" else None)
                self.assertNotIn(KEY, str(self.code))

    def test_someone_unknown_gets_nothing(self):
        self.assertRaises(KeyError, writer.Claude, "")

    def test_a_question_through_the_api(self):
        bad = good()
        bad["summary"] = "We won 3 times."
        self.server.replies = [answer(json.dumps(bad)), answer(json.dumps(good()))]
        claude = writer.Claude("discord")
        self.assertIn("inside for 32 minutes", self.write(claude)["summary"])
        self.assertEqual((self.code, claude.usage.calls), ([], 2))
        first, second = (b["messages"][0]["content"] for b in self.server.bodies)
        self.assertEqual(first[0], second[0])    # so the second try reads it from the cache
        self.assertEqual((len(first), len(second)), (1, 2))
        self.assertIn("was rejected", second[1]["text"])
        self.assertNotIn(KEY, json.dumps(self.server.bodies))

    def test_the_key_stays_in_use_for_the_rest_of_a_report(self):
        bad = good()
        bad["summary"] = "We won 3 times."
        self.login, self.server.replies = "used", [answer(json.dumps(bad)), answer(json.dumps(good()))]
        claude = writer.Claude("app")
        self.write(claude)
        self.assertEqual((len(self.code), claude.usage.calls), (1, 2))

    def test_rejected_drafts_are_no_reason_to_use_the_key(self):
        self.answer["summary"] = "We won 3 times."
        with self.assertRaisesRegex(writer.WriterError, "did not pass the checks"):
            self.write(writer.Claude("app"))
        self.assertEqual((len(self.code), self.server.requests), (writer.ATTEMPTS, []))

    def test_each_has_its_own_model(self):
        self.config.update(claude_model="haiku", claude_api_model="sonnet")
        self.write(writer.Claude("app"))
        self.assertEqual(self.code[0][self.code[0].index("--model") + 1], "haiku")
        self.server.replies = [answer(json.dumps(good()))]
        self.write(writer.Claude("discord"))
        self.assertEqual(self.server.bodies[0]["model"], "claude-sonnet-5-6")

    def test_discord_never_gets_the_login(self):
        """Whatever goes wrong with the API, and also when there is no key."""
        for kind, reply in (*self.API.items(), ("down", answer("{}")[:4])):
            self.server.replies = [reply]
            with self.assertRaises(writer.WriterError) as e:
                self.write(writer.Claude("discord"))
            self.assertEqual(e.exception.kind, kind)
        with mock.patch.dict(sys.modules, {"anthropic": None}), self.assertRaises(writer.WriterError):
            self.write(writer.Claude("discord"))
        with mock.patch.object(api, "URL", "http://127.0.0.1:1"), self.assertRaises(writer.WriterError):
            self.write(writer.Claude("discord"))
        self.config = {"claude_api_key": ""}
        with self.assertRaises(writer.WriterError) as e:
            self.write(writer.Claude("discord"))
        self.assertEqual((e.exception.kind, self.code), ("nokey", []))

    def test_when_both_fail(self):
        self.login, self.server.replies = "signedout", [self.API["credit"]]
        with self.assertRaisesRegex(writer.WriterError, "not signed in.*out of credit"):
            self.write(writer.Claude("app"))


@unittest.skipUnless(anthropic, "needs the anthropic package")
class Doctor(unittest.TestCase):
    def check(self, **settings):
        with mock.patch.object(writer, "find_claude", lambda configured="": None):
            return list(cli.checks({**config.DEFAULTS, "log_dir": ".", **settings}))

    def test_both_ways(self):
        missing = "Claude Code was not found. Install it from https://claude.com/claude-code and sign in."
        backup = " Until then, reviews use your API key as a backup."
        with mock.patch.object(api, "check_key") as check:
            lines = self.check(claude_api_key=KEY, claude_api_model="sonnet")
        check.assert_called_once_with(KEY, "sonnet")
        self.assertIn((False, missing + backup), lines)
        self.assertIn((True, "The Claude API key works with claude-sonnet-5-6"), lines)
        self.assertNotIn(KEY, str(lines))
        with mock.patch.object(api, "check_key", side_effect=api.Trouble("key", "no")):
            lines = self.check(claude_api_key=KEY)
        self.assertIn((False, missing), lines)
        self.assertIn(False, [ok for ok, text in lines if "accept the API key" in text])
        self.assertIn((False, missing), self.check())


if __name__ == "__main__":
    unittest.main()
