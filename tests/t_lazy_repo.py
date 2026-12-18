"""A room's repo is fetched when the AI is asked in that room, never just because it connected."""
import argparse, io, json, os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import connect

URL = "https://github.com/example/project"


class LazyRepo(unittest.TestCase):
    def test_connecting_downloads_nothing(self):
        reply = io.BytesIO(json.dumps({"tasks": [], "teamRepos": [URL]}).encode())
        with mock.patch.object(connect, "urlopen", return_value=reply), \
                mock.patch.object(connect, "make_query", return_value=""), \
                mock.patch.object(connect, "lookup_team_repo") as lookup:
            connect.poll_once(argparse.Namespace(hub="http://x", key="k"), None)
        lookup.assert_not_called()

    def test_being_asked_fetches_that_rooms_repo(self):
        backend = mock.Mock(spec=["run"])
        backend.run.return_value = "ok"
        msg = {"parts": [{"kind": "text", "text": "hi"}], "metadata": {"room": "dev", "teamRepo": URL}}
        with mock.patch.object(connect, "lookup_team_repo", return_value=None) as lookup, \
                mock.patch.object(connect, "prepare_repo", return_value=""):
            connect.answer_a2a({"id": 1, "method": "message/send", "params": {"message": msg}}, "a", "", backend)
        lookup.assert_called_once_with(URL)


if __name__ == "__main__":
    unittest.main()
