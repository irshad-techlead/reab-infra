import json
import unittest
from policy import SAFETY, decide, request_body

POLICY = ("a", "b")
def reply(raw, stop="stop", refusal=None):
    return {"choices": [{"finish_reason":stop,"message":{"content":raw,"refusal":refusal}}]}

class PolicyTests(unittest.TestCase):
    def test_thresholds(self):
        for key in POLICY + SAFETY:
            for score, expected in [(0,"approved"),(.349,"approved"),(.35,"review"),(.49,"review"),(.5,"rejected"),(1,"rejected")]:
                values = dict.fromkeys(POLICY + SAFETY, 0)
                values[key] = score
                self.assertEqual(decide(200, reply(json.dumps(values)), POLICY), expected)

    def test_invalid(self):
        for x in [-1, 2, True, None, "0", float("nan")]:
            values = dict.fromkeys(POLICY + SAFETY, 0)
            values["a"] = x
            with self.assertRaises(ValueError):
                decide(200, reply(json.dumps(values)), POLICY)
        for raw in ["{}", "[]", "{", '{"a":1,"a":0}']:
            with self.assertRaises(ValueError):
                decide(200, reply(raw), POLICY)

    def test_filtered(self):
        for status, obj in [(200, reply("", "content_filter")), (200, reply("", refusal="no")),
                            (400, {"error":{"code":"InputImageSensitiveContentDetected"}})]:
            self.assertEqual(decide(status, obj, POLICY), "review")

    def test_outage(self):
        for status in [429, 500, 503]:
            with self.assertRaises(ValueError):
                decide(status, {}, POLICY)
        with self.assertRaises(ValueError):
            decide(200, reply("{}", "length"), POLICY)
