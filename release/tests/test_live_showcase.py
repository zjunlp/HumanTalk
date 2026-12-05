import importlib.util
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("live_app", ROOT / "showcase/live/app.py")
live = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(live)


class LiveShowcaseTests(unittest.TestCase):
    def submit(self, text, **extra):
        body = json.dumps({"text": text}).encode()
        env = {"PATH_INFO": "/api/polish", "REQUEST_METHOD": "POST", "CONTENT_TYPE": "application/json",
               "CONTENT_LENGTH": str(len(body)), "wsgi.input": BytesIO(body), **extra}
        start = Mock()
        response = json.loads(b"".join(live.app(env, start)))
        return int(start.call_args.args[0][:3]), response

    def test_real_handler_dispatches_explicit_input(self):
        with patch.object(live, "MODEL", None), patch.object(live, "load_model") as loader:
            loader.return_value.polish.return_value = "仅测试接口"
            self.assertEqual(self.submit("请求一"), (200, {"checkpoint": 1704, "output": "仅测试接口"}))
            self.assertEqual(self.submit("请求二")[0], 200)
            loader.assert_called_once_with()
            loader.return_value.polish.assert_called_with("请求二")

    def test_errors_never_reveal_paths_or_return_canned_outputs(self):
        with patch.object(live, "MODEL", None), patch.object(live, "load_model", side_effect=RuntimeError("private path")):
            status, response = self.submit("完整测试稿")
            self.assertEqual(status, 503)
            self.assertNotIn("private", response["error"])
            self.assertNotIn("output", response)

    def test_reject_before_model_load(self):
        with patch.object(live, "load_model") as loader:
            self.assertEqual(self.submit("  ")[0], 400)
            self.assertEqual(self.submit("字" * 1201)[0], 400)
            self.assertEqual(self.submit("短稿", CONTENT_LENGTH="9999999")[0], 400)
            self.assertEqual(self.submit("短稿", HTTP_SEC_FETCH_SITE="cross-site")[0], 403)
            self.assertEqual(self.submit("短稿", CONTENT_TYPE="text/plain")[0], 403)
            with live.LOCK:
                self.assertEqual(self.submit("短稿")[0], 429)
            loader.assert_not_called()

    def test_gpu_requires_immutable_adapter_source(self):
        for revision in ("", "main", "a" * 39):
            with patch.dict(live.os.environ, {"HUMANTALK_ADAPTER_ID":"test/model", "HUMANTALK_ADAPTER_REVISION":revision}):
                with self.assertRaises(ValueError):
                    live.targets()
        with patch.dict(live.os.environ, {"HUMANTALK_ADAPTER_ID":"test/model", "HUMANTALK_ADAPTER_REVISION":"a" * 40}):
            self.assertEqual(live.targets(), ("test/model", "a" * 40))
