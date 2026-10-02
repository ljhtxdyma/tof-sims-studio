"""Tests for the CLI serve subcommand wiring."""
from __future__ import annotations

from fastapi.testclient import TestClient

from tof_sims_studio.cli import build_parser


class TestServeCommand:
    def test_parser_accepts_serve_defaults(self):
        args = build_parser().parse_args(["serve"])
        assert args.command == "serve"
        assert args.host == "127.0.0.1"
        assert args.port == 8765
        assert args.no_browser is False

    def test_parser_accepts_custom_port(self):
        args = build_parser().parse_args(["serve", "--port", "9000", "--no-browser"])
        assert args.port == 9000
        assert args.no_browser is True

    def test_serve_builds_working_app(self):
        from tof_sims_studio.server.app import create_app

        app = create_app()
        with TestClient(app) as client:
            assert client.get("/api/dataset").status_code == 200
            assert client.get("/").status_code == 200
