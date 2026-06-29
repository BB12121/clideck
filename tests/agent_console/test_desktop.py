import socket
import unittest
import os
from unittest.mock import patch

from agent_console import desktop


class DesktopLauncherTests(unittest.TestCase):
    def test_choose_port_returns_preferred_when_available(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])

        self.assertEqual(desktop.choose_port("127.0.0.1", port), port)

    def test_choose_port_returns_alternate_when_preferred_is_in_use(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            used_port = int(sock.getsockname()[1])

            alternate = desktop.choose_port("127.0.0.1", used_port)

        self.assertIsInstance(alternate, int)
        self.assertNotEqual(alternate, used_port)
        self.assertGreater(alternate, 0)

    def test_run_server_reuses_existing_ready_service(self):
        target = desktop.ServerTarget(host="127.0.0.1", port=7878)

        with patch.object(desktop, "is_ready", return_value=True):
            server, thread = desktop.run_server(target)

        self.assertIsNone(server)
        self.assertIsNone(thread)

    def test_run_server_does_not_reuse_loopback_service_for_lan_mode(self):
        target = desktop.ServerTarget(host="0.0.0.0", port=7878)
        fake_server = type("FakeServer", (), {"run": lambda self: None})()
        fake_thread = type("FakeThread", (), {"start": lambda self: None})()

        with (
            patch.object(desktop, "is_ready", return_value=True) as is_ready,
            patch.object(desktop.uvicorn, "Server", return_value=fake_server) as server_class,
            patch.object(desktop.threading, "Thread", return_value=fake_thread) as thread_class,
        ):
            server, thread = desktop.run_server(target)

        self.assertIs(server, fake_server)
        self.assertIs(thread, fake_thread)
        is_ready.assert_not_called()
        server_class.assert_called_once()
        thread_class.assert_called_once()

    def test_server_target_uses_loopback_url_for_lan_bind_host(self):
        target = desktop.ServerTarget(host="0.0.0.0", port=7878)

        self.assertEqual(target.app_url, "http://127.0.0.1:7878/agent-console/")

    def test_main_reuses_existing_preferred_service(self):
        opened_urls = []

        def fake_is_ready(url):
            return url == "http://127.0.0.1:7878/agent-console/"

        with (
            patch.object(desktop, "is_ready", side_effect=fake_is_ready),
            patch.object(desktop, "choose_port") as choose_port,
            patch.object(desktop, "run_server", return_value=(None, None)),
            patch.object(desktop, "wait_until_ready", return_value=True),
            patch.object(desktop, "open_window", side_effect=opened_urls.append),
        ):
            result = desktop.main(["--host", "127.0.0.1", "--port", "7878"])

        self.assertEqual(result, 0)
        choose_port.assert_not_called()
        self.assertEqual(opened_urls, ["http://127.0.0.1:7878/agent-console/"])

    def test_main_opens_loopback_window_when_binding_to_lan(self):
        opened_urls = []
        run_targets = []

        def fake_run_server(target):
            run_targets.append(target)
            return None, None

        with (
            patch.object(desktop, "is_ready", return_value=False),
            patch.object(desktop, "choose_port", return_value=7878),
            patch.object(desktop, "run_server", side_effect=fake_run_server),
            patch.object(desktop, "wait_until_ready", return_value=True),
            patch.object(desktop, "open_window", side_effect=opened_urls.append),
        ):
            result = desktop.main(["--host", "0.0.0.0", "--port", "7878"])

        self.assertEqual(result, 0)
        self.assertEqual(run_targets, [desktop.ServerTarget(host="0.0.0.0", port=7878)])
        self.assertEqual(opened_urls, ["http://127.0.0.1:7878/agent-console/"])

    def test_main_lan_mode_chooses_bindable_port_and_updates_mobile_environment(self):
        opened_urls = []
        run_targets = []

        def fake_run_server(target):
            run_targets.append(target)
            return None, None

        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(desktop, "is_ready", return_value=True),
            patch.object(desktop, "choose_port", return_value=9000) as choose_port,
            patch.object(desktop, "run_server", side_effect=fake_run_server),
            patch.object(desktop, "wait_until_ready", return_value=True),
            patch.object(desktop, "open_window", side_effect=opened_urls.append),
        ):
            result = desktop.main(["--host", "0.0.0.0", "--port", "7878"])
            server_host = os.environ.get("CLIDECK_SERVER_HOST")
            server_port = os.environ.get("CLIDECK_SERVER_PORT")

        self.assertEqual(result, 0)
        choose_port.assert_called_once_with("0.0.0.0", 7878)
        self.assertEqual(run_targets, [desktop.ServerTarget(host="0.0.0.0", port=9000)])
        self.assertEqual(opened_urls, ["http://127.0.0.1:9000/agent-console/"])
        self.assertEqual(server_host, "0.0.0.0")
        self.assertEqual(server_port, "9000")

    def test_main_stops_started_server_after_window_closes(self):
        fake_server = type("FakeServer", (), {"should_exit": False})()
        fake_thread = type("FakeThread", (), {"join": lambda self, timeout=None: None})()

        with (
            patch.object(desktop, "is_ready", return_value=False),
            patch.object(desktop, "choose_port", return_value=9000),
            patch.object(desktop, "run_server", return_value=(fake_server, fake_thread)),
            patch.object(desktop, "wait_until_ready", return_value=True),
            patch.object(desktop, "open_window", return_value=None),
        ):
            result = desktop.main(["--host", "127.0.0.1", "--port", "7878"])

        self.assertEqual(result, 0)
        self.assertTrue(fake_server.should_exit)


if __name__ == "__main__":
    unittest.main()
