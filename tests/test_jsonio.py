"""Recovering JSON from a model response.

Every repair here must be purely syntactic. The tests check both that malformed
responses are recovered and, more importantly, that recovery never invents a
field: a truncated response should come back short, not come back complete.
"""

from __future__ import annotations

import unittest

from index.jsonio import JSONRepairError, parse_json_response


class TestCleanResponses(unittest.TestCase):
    def test_plain_json(self):
        payload, method = parse_json_response('{"fields": {"a": 1}}')
        self.assertEqual(payload, {"fields": {"a": 1}})
        self.assertEqual(method, "direct")

    def test_surrounding_whitespace(self):
        payload, method = parse_json_response('\n\n  {"a": 1}  \n')
        self.assertEqual(payload, {"a": 1})
        self.assertEqual(method, "direct")

    def test_unicode_is_preserved(self):
        payload, _ = parse_json_response('{"name": "Société Générale"}')
        self.assertEqual(payload["name"], "Société Générale")


class TestRepairs(unittest.TestCase):
    def test_fenced_block(self):
        payload, method = parse_json_response('```json\n{"a": 1}\n```')
        self.assertEqual(payload, {"a": 1})
        self.assertEqual(method, "fenced")

    def test_fenced_block_without_a_language_tag(self):
        payload, _ = parse_json_response('```\n{"a": 1}\n```')
        self.assertEqual(payload, {"a": 1})

    def test_preamble_prose(self):
        payload, method = parse_json_response(
            'Here is the extracted data:\n{"a": 1}\nLet me know if you need more.'
        )
        self.assertEqual(payload, {"a": 1})
        self.assertEqual(method, "scan")

    def test_trailing_comma(self):
        payload, method = parse_json_response('Result: {"a": 1, "b": 2,}')
        self.assertEqual(payload, {"a": 1, "b": 2})
        self.assertEqual(method, "repaired")

    def test_truncated_object_is_closed(self):
        payload, method = parse_json_response('{"fields": {"a": {"value": "x"')
        self.assertEqual(method, "closed")
        self.assertIn("fields", payload)

    def test_truncation_does_not_invent_fields(self):
        """A response cut short must come back short."""
        payload, _ = parse_json_response(
            '{"fields": {"a": {"value": "1"}, "b": {"value": "2"}, "c": {"val'
        )
        self.assertIn("a", payload["fields"])
        self.assertIn("b", payload["fields"])
        self.assertNotIn("c", payload["fields"])

    def test_braces_inside_strings_are_not_counted(self):
        payload, _ = parse_json_response(
            'Answer: {"evidence": "the clause {a} applies", "value": "1"}'
        )
        self.assertEqual(payload["evidence"], "the clause {a} applies")

    def test_escaped_quotes_inside_strings(self):
        payload, _ = parse_json_response(
            '{"evidence": "he said \\"assets\\" clearly"}'
        )
        self.assertIn("assets", payload["evidence"])


class TestFailures(unittest.TestCase):
    def test_empty_response(self):
        with self.assertRaises(JSONRepairError):
            parse_json_response("")

    def test_whitespace_only(self):
        with self.assertRaises(JSONRepairError):
            parse_json_response("   \n  ")

    def test_prose_with_no_json(self):
        with self.assertRaises(JSONRepairError):
            parse_json_response("I could not find the requested fields.")

    def test_a_bare_array_is_not_accepted(self):
        # The contract is an object. A list is a different shape and silently
        # accepting it would push the failure downstream.
        with self.assertRaises(JSONRepairError):
            parse_json_response("[1, 2, 3]")

    def test_error_message_quotes_the_response(self):
        with self.assertRaises(JSONRepairError) as caught:
            parse_json_response("not json at all")
        self.assertIn("not json", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
