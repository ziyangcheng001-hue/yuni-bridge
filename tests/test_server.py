import io
import tempfile
import time
import unittest
from pathlib import Path

from backend import server


class BridgeApiTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        server.RECEIVE_DIR = Path(self.temp_dir.name) / "received"
        server.DEVICE_INBOX_DIR = server.RECEIVE_DIR / ".device-inboxes"
        server.RUNTIME_DIR = Path(self.temp_dir.name) / "runtime"
        server.TUNNEL_STATE_FILE = server.RUNTIME_DIR / "tunnel.json"
        server.REMOTE_AUTH_FILE = server.RECEIVE_DIR / ".remote-devices.json"
        server.RECEIVE_DIR.mkdir(parents=True)
        server.DEVICE_INBOX_DIR.mkdir(parents=True)
        server.RUNTIME_DIR.mkdir(parents=True)
        server.devices.clear()
        server.remote_authorizations.clear()
        server.pairing_attempts.clear()
        server.rotate_pairing_code()
        self.client = server.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def register(self, name, remote_addr):
        response = self.client.post(
            "/api/device/register",
            json={"name": name, "kind": "phone" if remote_addr != "127.0.0.1" else "computer"},
            environ_overrides={"REMOTE_ADDR": remote_addr},
        )
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    @staticmethod
    def headers(identity):
        return {
            "X-Device-ID": identity["id"],
            "X-Device-Secret": identity["secret"],
        }

    def upload(self, sender, target_id, name="测试文件.txt", path="资料/测试文件.txt", content=b"hello"):
        return self.client.post(
            "/api/transfers",
            headers=self.headers(sender),
            data={
                "target_id": target_id,
                "paths": path,
                "files": (io.BytesIO(content), name),
            },
            content_type="multipart/form-data",
        )

    def test_phone_can_send_unicode_file_to_host_and_host_can_download_it(self):
        host = self.register("工作电脑", "127.0.0.1")
        phone = self.register("我的手机", "192.168.1.50")

        response = self.upload(phone, "host", path="../资料/中文 文件.txt", content="屿你桥".encode())
        self.assertEqual(response.status_code, 201)
        transfer = response.get_json()
        self.assertEqual(transfer["files"][0]["path"], "资料/中文 文件.txt")
        upload_temp_dir = server.RUNTIME_DIR / "uploads"
        self.assertEqual(list(upload_temp_dir.glob("yuni-upload-*.tmp")), [])

        inbox = self.client.get("/api/inbox", headers=self.headers(host))
        self.assertEqual(inbox.status_code, 200)
        self.assertEqual(len(inbox.get_json()), 1)

        file_info = transfer["files"][0]
        download = self.client.get(
            f"/api/transfers/{transfer['id']}/files/{file_info['id']}",
            headers=self.headers(host),
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.data, "屿你桥".encode())
        download.close()

    def test_host_can_send_to_phone_and_phone_can_delete_transfer(self):
        host = self.register("工作电脑", "127.0.0.1")
        phone = self.register("我的手机", "192.168.1.50")

        response = self.upload(host, phone["id"], content=b"from-host")
        self.assertEqual(response.status_code, 201)
        transfer = response.get_json()

        inbox = self.client.get("/api/inbox", headers=self.headers(phone))
        self.assertEqual(len(inbox.get_json()), 1)
        deleted = self.client.delete(f"/api/transfers/{transfer['id']}", headers=self.headers(phone))
        self.assertEqual(deleted.status_code, 200)
        inbox = self.client.get("/api/inbox", headers=self.headers(phone))
        self.assertEqual(inbox.get_json(), [])

    def test_devices_are_scoped_and_offline_target_is_rejected(self):
        host = self.register("工作电脑", "127.0.0.1")
        phone = self.register("我的手机", "192.168.1.50")
        devices = self.client.get("/api/devices", headers=self.headers(host)).get_json()
        self.assertEqual([item["id"] for item in devices], [phone["id"]])

        server.devices[phone["id"]]["last_seen"] = time.time() - server.DEVICE_TTL_SECONDS - 1
        response = self.upload(host, phone["id"])
        self.assertEqual(response.status_code, 409)

    def test_inbox_requires_valid_credentials(self):
        response = self.client.get("/api/inbox")
        self.assertEqual(response.status_code, 401)

    def test_remote_device_requires_one_time_code_and_persists_authorization(self):
        host = self.register("工作电脑", "127.0.0.1")
        cloudflare_headers = {"CF-Connecting-IP": "203.0.113.20", "Cf-Ray": "test-ray"}

        denied = self.client.post(
            "/api/device/register",
            headers=cloudflare_headers,
            json={"name": "远程手机", "kind": "phone"},
        )
        self.assertEqual(denied.status_code, 403)
        self.assertTrue(denied.get_json()["code_required"])

        pairing = self.client.get("/api/pairing", headers=self.headers(host)).get_json()
        paired = self.client.post(
            "/api/device/register",
            headers=cloudflare_headers,
            json={"name": "远程手机", "kind": "phone", "pairing_code": pairing["code"]},
        )
        self.assertEqual(paired.status_code, 200)
        identity = paired.get_json()
        self.assertEqual(identity["origin"], "remote")

        stale_code = self.client.post(
            "/api/device/register",
            headers={"CF-Connecting-IP": "203.0.113.21", "Cf-Ray": "test-ray-2"},
            json={"name": "另一台手机", "kind": "phone", "pairing_code": pairing["code"]},
        )
        self.assertEqual(stale_code.status_code, 403)

        server.devices.clear()
        restored = self.client.post(
            "/api/device/register",
            headers=cloudflare_headers,
            json={"id": identity["id"], "secret": identity["secret"], "name": "远程手机", "kind": "phone"},
        )
        self.assertEqual(restored.status_code, 200)

        cancelled = self.client.delete("/api/pairing", headers=self.headers(restored.get_json()))
        self.assertEqual(cancelled.status_code, 200)
        self.assertNotIn(identity["id"], server.remote_authorizations)
        self.assertNotIn(identity["id"], server.devices)

        denied_after_cancel = self.client.post(
            "/api/device/register",
            headers=cloudflare_headers,
            json={"id": identity["id"], "secret": identity["secret"], "name": "远程手机", "kind": "phone"},
        )
        self.assertEqual(denied_after_cancel.status_code, 403)
        self.assertTrue(denied_after_cancel.get_json()["code_required"])

    def test_lan_device_cannot_cancel_remote_pairing(self):
        phone = self.register("局域网手机", "192.168.1.50")
        response = self.client.delete("/api/pairing", headers=self.headers(phone))
        self.assertEqual(response.status_code, 403)
        self.assertIn(phone["id"], server.devices)

    def test_remote_pairing_expires_after_ten_minutes_without_activity(self):
        host = self.register("工作电脑", "127.0.0.1")
        cloudflare_headers = {"CF-Connecting-IP": "203.0.113.30", "Cf-Ray": "expiry-test"}
        pairing = self.client.get("/api/pairing", headers=self.headers(host)).get_json()
        paired = self.client.post(
            "/api/device/register",
            headers=cloudflare_headers,
            json={"name": "临时远程设备", "kind": "browser", "pairing_code": pairing["code"]},
        ).get_json()

        server.remote_authorizations[paired["id"]]["last_seen"] = time.time() - server.REMOTE_IDLE_TTL_SECONDS + 1
        server.devices.clear()
        still_active = self.client.post(
            "/api/device/register",
            headers=cloudflare_headers,
            json={"id": paired["id"], "secret": paired["secret"], "name": paired["name"], "kind": paired["kind"]},
        )
        self.assertEqual(still_active.status_code, 200)

        server.remote_authorizations[paired["id"]]["last_seen"] = time.time() - server.REMOTE_IDLE_TTL_SECONDS - 1
        expired = self.client.post(
            "/api/device/register",
            headers=cloudflare_headers,
            json={"id": paired["id"], "secret": paired["secret"], "name": paired["name"], "kind": paired["kind"]},
        )

        self.assertEqual(expired.status_code, 403)
        self.assertTrue(expired.get_json()["code_required"])
        self.assertNotIn(paired["id"], server.remote_authorizations)
        self.assertNotIn(paired["id"], server.devices)

    def test_remote_status_does_not_expose_tunnel_url(self):
        server.TUNNEL_STATE_FILE.write_text(
            '{"url":"https://example-name.trycloudflare.com","updated_at":%s}' % time.time(),
            encoding="utf-8",
        )
        local_status = self.client.get("/api/status", environ_overrides={"REMOTE_ADDR": "127.0.0.1"}).get_json()
        remote_status = self.client.get(
            "/api/status",
            headers={"CF-Connecting-IP": "203.0.113.20", "Cf-Ray": "test-ray"},
        ).get_json()
        self.assertEqual(local_status["remote_url"], "https://example-name.trycloudflare.com")
        self.assertIsNone(remote_status["remote_url"])


if __name__ == "__main__":
    unittest.main()
