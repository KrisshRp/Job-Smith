"""Reading a provider's answer: agy often returns its JSON twice, back to back."""
import json, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import ai  # noqa: E402

A = {"cv": {"domain": "a"}, "cover_letter": "first", "email": None}
B = {"cover_letter": "second", "cv": {"domain": "a"}, "email": None}


def envelope(response):
    return json.dumps({"status": "SUCCESS", "response": response, "json_schema": {"properties": {"cover_letter": {"type": "string"}}}})


class ExtractTests(unittest.TestCase):
    def test_answer_written_twice_gives_the_first(self):
        out = envelope(json.dumps(A, indent=2) + "\n" + json.dumps(B))
        self.assertEqual(ai.extract_json(out, "cover_letter")["cover_letter"], "first")

    def test_single_and_fenced_answers_still_work(self):
        self.assertEqual(ai.extract_json(envelope(json.dumps(A)), "cover_letter")["cover_letter"], "first")
        self.assertEqual(ai.extract_json(envelope("```json\n" + json.dumps(A) + "\n```"), "cover_letter")["cover_letter"], "first")

    def test_the_fitting_object_is_taken_when_the_first_lacks_the_key(self):
        out = envelope(json.dumps({"note": "thinking"}) + json.dumps(B))
        self.assertEqual(ai.extract_json(out, "cover_letter")["cover_letter"], "second")

    def test_broken_answer_is_still_refused(self):
        self.assertIsNone(ai.extract_json(envelope(json.dumps(A)[:-10]), "cover_letter"))


if __name__ == "__main__":
    unittest.main()
