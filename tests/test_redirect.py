"""An old server with REDIRECT_TO forwards every page to the new address and still answers its health check."""
import unittest

from app import main
from tests.base import client


class MovedSite(unittest.TestCase):
    def setUp(self):
        self._was = main.REDIRECT_TO
        main.REDIRECT_TO = "https://new.example"

    def tearDown(self):
        main.REDIRECT_TO = self._was

    def test_pages_forward_and_health_answers(self):
        r = client.get("/", follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (302, "https://new.example/"))
        r = client.get("/api/units?kind=station", follow_redirects=False)
        self.assertEqual(r.headers["location"], "https://new.example/api/units?kind=station")
        h = client.get("/api/health")
        self.assertEqual((h.status_code, h.json()["redirect"]), (200, "https://new.example"))
