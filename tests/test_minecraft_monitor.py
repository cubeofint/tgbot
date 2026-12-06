"""Tests for Minecraft monitor config parsing."""
from __future__ import annotations

from app.services.minecraft_monitor import parse_minecraft_servers


def test_parse_plain_host():
    servers = parse_minecraft_servers("play.example.com")
    assert len(servers) == 1
    assert servers[0].host == "play.example.com"
    assert servers[0].port == 25565
    assert servers[0].label == "play.example.com"


def test_parse_host_port_and_label():
    servers = parse_minecraft_servers(
        "Lobby|play.example.com:25566, mc2.example.org:25565"
    )
    assert len(servers) == 2
    assert servers[0].label == "Lobby"
    assert servers[0].host == "play.example.com"
    assert servers[0].port == 25566
    assert servers[1].host == "mc2.example.org"
    assert servers[1].port == 25565


def test_parse_empty():
    assert parse_minecraft_servers("") == []
    assert parse_minecraft_servers("  ,  ") == []
