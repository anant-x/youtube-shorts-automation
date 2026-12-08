import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import uploader


class OAuthTokenTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.token = Path(directory.name) / "token.json"
        self.legacy = Path(directory.name) / "token.pickle"
        paths = patch.multiple(
            uploader, TOKEN_JSON_PATH=self.token, TOKEN_PICKLE_PATH=self.legacy
        )
        paths.start()
        self.addCleanup(paths.stop)

    def test_load_valid_json_secret(self):
        data = {"refresh_token": "placeholder"}
        encoded = base64.b64encode(json.dumps(data).encode()).decode()
        with patch.dict("os.environ", {"GOOGLE_TOKEN": encoded}, clear=True):
            uploader.ensure_token_file()
        self.assertEqual(json.loads(self.token.read_text()), data)

    def test_non_json_secret_is_rejected_without_writing_a_file(self):
        encoded = base64.b64encode(b"not JSON").decode()
        with patch.dict("os.environ", {"GOOGLE_TOKEN": encoded}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "base64-encoded token.json"):
                uploader.ensure_token_file()
        self.assertFalse(self.token.exists())
        self.assertFalse(self.legacy.exists())

    def test_legacy_file_is_not_loaded(self):
        self.legacy.write_bytes(b"not JSON")
        with patch.dict("os.environ", {}, clear=True):
            uploader.ensure_token_file()
        self.assertFalse(self.token.exists())
        self.assertEqual(self.legacy.read_bytes(), b"not JSON")

    def test_missing_token_can_enter_local_oauth_without_reading_a_token(self):
        flow = Mock()
        fake_flow = Mock(InstalledAppFlow=Mock())
        fake_flow.InstalledAppFlow.from_client_secrets_file.return_value = flow
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.dict("sys.modules", {
                "google.auth.transport.requests": Mock(),
                "google_auth_oauthlib.flow": fake_flow,
            }),
            patch.object(uploader, "ensure_credentials_file"),
            patch.object(uploader, "save_token_json") as save,
            patch.object(uploader, "load_authorized_user_credentials") as load,
        ):
            self.assertIs(uploader.get_credentials(), flow.run_local_server.return_value)
        load.assert_not_called()
        flow.run_local_server.assert_called_once()
        save.assert_called_once_with(flow.run_local_server.return_value)


if __name__ == "__main__":
    unittest.main()
