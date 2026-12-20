"""Offline checks. Run from the repository root with python -m unittest discover -s tests."""

from io import StringIO
import json
from pathlib import Path, PureWindowsPath
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = "the-riftbreaker.kvp"


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json(stream):
    return json.load(stream, object_pairs_hook=unique_object)


def read_json(name):
    with (ROOT / name).open(encoding="utf-8-sig") as stream:
        return load_json(stream)


def parse_port(value):
    # bool is an int subclass, and int(float) silently truncates.
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    raise ValueError(f"Expected an integer port, got {value!r}")


class ValidationTests(unittest.TestCase):
    def test_port_requires_an_integer_or_decimal_digits(self):
        for value in (6321.5, 6321.0, True, False, "6_321", "+6321", "6321.5", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_port(value)
        self.assertEqual(parse_port(6321), 6321)
        self.assertEqual(parse_port("6321"), 6321)

    def test_duplicate_json_keys_cannot_mask_a_conflicting_port(self):
        with self.assertRaisesRegex(ValueError, "Duplicate JSON key: Port"):
            load_json(StringIO('[{"Port": 1, "Port": 6321}]'))


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.kvp = {}
        lines = (ROOT / TEMPLATE).read_text(encoding="utf-8-sig").splitlines()
        for number, line in enumerate(lines, 1):
            if not line.strip() or line.lstrip().startswith(("#", ";")):
                continue
            key, separator, value = line.partition("=")
            self.assertTrue(separator and key, f"Malformed template line {number}")
            if key in self.kvp:
                self.fail(f"Duplicate template key: {key}")
            self.kvp[key] = value

    def test_manifest_and_file_references(self):
        self.assertEqual(read_json("manifest.json")["repotype"], "AppTemplates")
        self.assertEqual(self.kvp["Meta.ConfigRoot"], TEMPLATE)
        for key, filename in [
            ("Meta.ConfigManifest", "the-riftbreakerconfig.json"),
            ("Meta.MetaConfigManifest", "the-riftbreakermetaconfig.json"),
            ("App.UpdateSources", "the-riftbreakerupdates.json"),
        ]:
            with self.subTest(key=key):
                reference = f"@IncludeJson[{filename}]" if key.startswith("App.") else filename
                self.assertEqual(self.kvp[key], reference)
                self.assertIsInstance(read_json(filename), list)

    def test_port_bindings_and_references(self):
        ports = {}
        bindings = set()
        include = re.fullmatch(r"@IncludeJson\[([^\[\]/\\:]+\.json)\]", self.kvp["App.Ports"])
        self.assertIsNotNone(include, "Malformed App.Ports include")
        filename = include.group(1)
        self.assertTrue((ROOT / filename).is_file(), f"Missing ports file: {filename}")
        rows = read_json(filename)
        self.assertIsInstance(rows, list)
        for row in rows:
            ref = row["Ref"]
            self.assertTrue(ref.strip())
            self.assertNotIn(ref, ports, f"Duplicate port reference: {ref}")
            port = parse_port(row["Port"])
            self.assertTrue(1 <= port <= 65535, f"Invalid port for {ref}: {port}")
            ports[ref] = port
            protocol = row["Protocol"].upper()
            self.assertIn(protocol, ("TCP", "UDP", "BOTH"))
            transports = ("TCP", "UDP") if protocol == "BOTH" else (protocol,)
            for transport in transports:
                self.assertNotIn((transport, port), bindings, f"Duplicate {transport} port {port}")
                bindings.add((transport, port))

        self.assertEqual(ports["MainGamePort"], 6321)  # Documented LAN default.
        self.assertTrue(self.kvp["App.PrimaryApplicationPortRef"])
        for key, ref in self.kvp.items():
            if key.endswith("PortRef") and ref:
                self.assertIn(ref, ports, f"{key} references undeclared port {ref}")

    def test_server_install_and_launch_paths(self):
        # The dedicated server has a different Steam ID from the retail game.
        updates = read_json("the-riftbreakerupdates.json")
        steam_ids = [
            row["UpdateSourceData"] for row in updates if row["UpdateSource"] == "SteamCMD"
        ]
        self.assertEqual(steam_ids, ["4114030"])
        server = PureWindowsPath(steam_ids[0])
        self.assertEqual(
            PureWindowsPath(self.kvp["App.BaseDirectory"]),
            PureWindowsPath(self.kvp["App.RootDir"]) / server,
        )
        self.assertEqual(PureWindowsPath(self.kvp["App.WorkingDir"]), server / "bin")
        self.assertEqual(
            PureWindowsPath(self.kvp["App.ExecutableWin"]),
            server / "bin" / "DedicatedServer.exe",
        )

    def test_game_id_matches_store_listing(self):
        env = load_json(StringIO(self.kvp["App.EnvironmentVariables"]))
        for key in ("SteamAppId", "SteamGameId", "STEAMAPPID"):
            self.assertEqual(env[key], "780310", key)
        self.assertIn("/app/780310/", self.kvp["Meta.URL"])
        self.assertEqual(self.kvp["Meta.DisplayImageSource"], "steam:780310")
