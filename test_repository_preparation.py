"""Offline checks; never import the assistant or access Windows devices."""

import ast
import json
import math
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent


def configuration_namespace():
    tree = ast.parse((ROOT / "smart_tv_info.py").read_text(encoding="utf-8-sig"))
    namespace = {"Path": Path, "json": json, "math": math}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"DEFAULTS", "WEATHER_URLS"}:
                    namespace[target.id] = ast.literal_eval(node.value)
    definitions = [
        node for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef))
        and node.name in {"InfoError", "number", "load_config"}
    ]
    exec(compile(ast.Module(body=definitions, type_ignores=[]),
                 "<isolated-config-check>", "exec"), namespace)
    return tree, namespace


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.tree, self.namespace = configuration_namespace()

    def load(self, data):
        with mock.patch.object(Path, "read_text", return_value=json.dumps(data)):
            return self.namespace["load_config"](Path("mock-config.json"))

    def test_missing_configuration_has_no_personal_location(self):
        with mock.patch.object(Path, "read_text", side_effect=FileNotFoundError):
            result = self.namespace["load_config"](Path("missing-config.json"))
        self.assertIsNone(result["weather_location"])

    def test_example_configuration_is_valid_without_a_location(self):
        sample = json.loads((ROOT / "smart_voice_tv_config.example.json").read_text(encoding="utf-8"))
        self.assertIsNone(sample["weather_location"])
        result = self.load(sample)
        self.assertIsNone(result["weather_location"])
        self.assertFalse(result["paid_search_enabled"])

    def test_private_configuration_supplies_the_location(self):
        location = {"name": "Example city", "latitude": 12.5, "longitude": 45.5}
        result = self.load({"weather_location": location})
        self.assertEqual(result["weather_location"], location)
        self.assertEqual(result["tts_voice"], self.namespace["DEFAULTS"]["tts_voice"])

    def test_invalid_locations_are_still_rejected(self):
        invalid = [
            {"name": "", "latitude": 0, "longitude": 0},
            {"name": "Example", "latitude": 91, "longitude": 0},
            {"name": "Example", "latitude": 0, "longitude": 181},
            {"name": "Example", "latitude": True, "longitude": 0},
            {"name": "Example", "latitude": float("nan"), "longitude": 0},
        ]
        for location in invalid:
            with self.subTest(location=location):
                with self.assertRaises(self.namespace["InfoError"]):
                    self.load({"weather_location": location})

    def test_unconfigured_weather_stops_before_network_access(self):
        engine = next(n for n in self.tree.body if isinstance(n, ast.ClassDef) and n.name == "InfoEngine")
        weather = next(n for n in engine.body if isinstance(n, ast.FunctionDef) and n.name == "weather")
        exec(compile(ast.Module(body=[weather], type_ignores=[]),
                     "<isolated-weather-check>", "exec"), self.namespace)
        http = mock.Mock()
        instance = SimpleNamespace(config={"weather_location": None}, http=http)
        with self.assertRaises(self.namespace["InfoError"]):
            self.namespace["weather"](instance, "weather")
        self.assertEqual(http.mock_calls, [])


class UserPathTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((ROOT / "smart_voice_tv.py").read_text(encoding="utf-8-sig"))
        self.expressions = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in {"MEMORY_FILE", "user_prof"}:
                        self.expressions[target.id] = compile(ast.Expression(body=node.value),
                                                              "<isolated-user-path-check>", "eval")
        self.assertEqual(set(self.expressions), {"MEMORY_FILE", "user_prof"})
        self.profile = str(ROOT / "example-profile")

    def assert_paths(self):
        namespace = {"os": os, "Path": Path}
        self.assertEqual(eval(self.expressions["user_prof"], namespace), self.profile)
        self.assertEqual(eval(self.expressions["MEMORY_FILE"], namespace),
                         os.path.join(self.profile, "meomeo_memory.json"))

    def test_existing_userprofile_keeps_the_same_paths(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": self.profile}):
            with mock.patch.object(Path, "home", side_effect=AssertionError("Fallback not expected")):
                self.assert_paths()

    def test_missing_userprofile_uses_dynamic_home(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(Path, "home", return_value=Path(self.profile)):
                self.assert_paths()


if __name__ == "__main__":
    unittest.main()
