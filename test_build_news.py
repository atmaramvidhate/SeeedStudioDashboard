"""Run with: python3 -m unittest"""

import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import build_news as b

NOW = datetime(2026, 12, 25, 22, 0, tzinfo=timezone.utc)


def item(n, source="The Decoder", hours=1, summary="Something happened. It matters a lot.", **extra):
    return b.make_item(source, f"Title {n}", summary, f"https://example.com/{n}",
                       NOW - timedelta(hours=hours), **extra)


def draft(n, topic="Research", importance=6, existing=""):
    return {"items": [n], "existing": existing, "topic": topic, "importance": importance,
            "title": f"Story {n}", "lead": "First. Second.", "brief": "Short."}


def empty():
    return {"stories": [], "seen": {}, "slots": {}}


def ids(news):
    return [page[slot]["title"] for page in news["pages"] for slot in b.SLOTS]


class Text(unittest.TestCase):
    def test_clean_removes_html_entities_and_source_tags(self):
        self.assertEqual(b.clean("<p>Nvidia&#8217;s  plan [apnews.com#1][x.co.uk#12].</p>"),
                         "Nvidia’s plan.")

    def test_fit_ends_on_a_sentence_and_ignores_abbreviations(self):
        text = "The U.S. acted on Dec. 23 after talks. " + "word " * 80
        self.assertEqual(b.fit(text, 60), "The U.S. acted on Dec. 23 after talks.")

    def test_fit_cuts_at_a_word_when_no_sentence_fits(self):
        result = b.fit("word " * 80, 50)
        self.assertLessEqual(len(result), 50)
        self.assertTrue(result.endswith("word…"))

    def test_rss_and_atom(self):
        rss = b"<rss><channel><item><title>A</title><link>https://a</link><description>d</description>" \
              b"<pubDate>Fri, 25 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"
        atom = b"<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>B</title><link href='https://b'/>" \
               b"<summary>s</summary><updated>2026-12-25T10:00:00Z</updated></entry></feed>"
        self.assertEqual(b.parse_rss("X", rss)[0]["url"], "https://a")
        self.assertEqual(b.parse_rss("X", atom)[0]["url"], "https://b")


class Build(unittest.TestCase):
    def run_build(self, items, state, drafts, now=NOW):
        with mock.patch.object(b, "edit_with_gemini", return_value=drafts) as call:
            news, new_state = b.build(items, state, "key", now)
        return news, new_state, call

    def test_full_edition_has_no_repeats_and_every_topic(self):
        items = [item(n) for n in range(20)]
        drafts = [draft(n, "Business", 8) for n in range(16)]
        drafts += [draft(16, "Research", 5), draft(17, "Policy & Safety", 5),
                   draft(18, "Models & Tools", 5)]
        news, _, _ = self.run_build(items, empty(), drafts)
        self.assertEqual(len(set(ids(news))), b.TOTAL)
        topics = {page[s]["topic"] for page in news["pages"] for s in b.SLOTS}
        self.assertEqual(topics, set(b.TOPICS))

    def test_minor_news_does_not_force_a_topic_in(self):
        items = [item(n) for n in range(14)]
        drafts = [draft(n, "Business", 8) for n in range(13)] + [draft(13, "Research", 2)]
        news, _, _ = self.run_build(items, empty(), drafts)
        self.assertNotIn("Story 13", ids(news))

    def test_gemini_is_not_called_without_new_items(self):
        items = [item(n) for n in range(12)]
        _, state, _ = self.run_build(items, empty(), [draft(n) for n in range(12)])
        news, _, call = self.run_build(items, state, [])
        call.assert_not_called()
        self.assertEqual(len(set(ids(news))), 12)

    def test_stories_keep_their_slot_between_runs(self):
        items = [item(n) for n in range(12)]
        first, state, _ = self.run_build(items, empty(), [draft(n) for n in range(12)])
        second, _, _ = self.run_build(items, state, [], NOW + timedelta(minutes=30))
        self.assertEqual(ids(first), ids(second))

    def test_breaking_story_becomes_a_lead(self):
        items = [item(n, hours=6) for n in range(12)]
        _, state, _ = self.run_build(items, empty(), [draft(n) for n in range(12)])
        news, _, _ = self.run_build(items + [item(99, hours=0)], state, [draft(0, importance=10) | {"title": "Big"}])
        self.assertIn("Big", [p["s1"]["title"] for p in news["pages"]])

    def test_update_merges_into_the_existing_story(self):
        items = [item(n) for n in range(12)]
        _, state, _ = self.run_build(items, empty(), [draft(n) for n in range(12)])
        target = state["stories"][0]["id"]
        news, after, _ = self.run_build(items + [item(50)], state,
                                        [draft(0, importance=9, existing=target) | {"title": "Updated story"}])
        self.assertEqual(len(after["stories"]), 12)
        self.assertIn("Updated story", ids(news))

    def test_bad_drafts_are_ignored(self):
        items = [item(n) for n in range(3)] + [item(3, "Hacker News", summary="", signal="title only")]
        bad = [{"items": [99]}, draft(50), draft(1, topic="Sports"), "junk", draft(3), draft(0)]
        _, state, _ = self.run_build(items, empty(), bad)
        self.assertEqual([s["title"] for s in state["stories"]], ["Story 0"])

    def test_old_stories_expire(self):
        items = [item(n) for n in range(12)]
        _, state, _ = self.run_build(items, empty(), [draft(n) for n in range(12)])
        fresh = [b.make_item("The Decoder", "N", "New. News.", "https://e.com/n", NOW + timedelta(hours=40))]
        _, later, _ = self.run_build(fresh, state, [draft(0)], NOW + timedelta(hours=40))
        self.assertEqual(len(later["stories"]), 1)

    def test_quiet_day_fills_every_slot(self):
        news, _, _ = self.run_build([item(n) for n in range(7)], empty(), [draft(n) for n in range(7)])
        self.assertTrue(all(ids(news)))
        for page in news["pages"]:
            self.assertEqual(len({page[s]["title"] for s in b.SLOTS}), len(b.SLOTS))

    def test_failure_keeps_stories_and_retries_items(self):
        items = [item(n) for n in range(12)]
        _, state, _ = self.run_build(items, empty(), [draft(n) for n in range(12)])
        before = copy.deepcopy(state)
        with mock.patch.object(b, "edit_with_gemini", side_effect=b.GeminiError("quota")):
            _, after = b.build(items + [item(77)], state, "key", NOW)
        self.assertEqual(after["stories"], before["stories"])
        self.assertNotIn(item(77)["key"], after["seen"])

    def test_works_without_a_key(self):
        items = [item(n, category="research") for n in range(8)]
        items += [item(n + 20, "Kagi News", category="Ai Regulation", outlets=30) for n in range(6)]
        news, state = b.build(items, empty(), "", NOW)
        self.assertEqual(len(set(ids(news))), b.TOTAL)
        self.assertEqual(state["stories"], [])
        self.assertEqual(news["pages"][0]["s1"]["topic"], "Policy & Safety")


class ReadingPage(unittest.TestCase):
    def test_lists_every_story_once_with_safe_links(self):
        news, _ = b.build([item(n) for n in range(b.TOTAL)], empty(), "", NOW)
        story = news["now"]["s1"]
        story["title"] = "A [trick](x) <b>"
        story["links"] = [{"source": "Techmeme", "url": "https://e.com/a_(1)"},
                          {"source": "X", "url": "javascript:alert(1)"}]
        page = b.reading_page(news)
        self.assertEqual(page.count("### "), b.TOTAL)
        self.assertIn("[Read at Techmeme](<https://e.com/a_(1)>)", page)
        self.assertIn(r"A \[trick\](x) \<b\>", page)
        self.assertNotIn("javascript:", page)


class Turns(unittest.TestCase):
    def layout(self, **first):
        old = (NOW - timedelta(hours=5)).isoformat()
        return {f"{p}.s1": {"importance": 8, "first_seen": old, "time": old} | first.get(f"p{p}", {})
                for p in range(b.PAGES)}

    def test_every_set_is_seen_at_30_and_at_60_minutes(self):
        for minutes in (30, 60):
            for start in (0, 30):
                shown = []
                for n in range(9):
                    shown.append(b.current_page(
                        self.layout(), NOW + timedelta(minutes=start + minutes * n), shown))
                self.assertTrue(all(x != y for x, y in zip(shown, shown[1:])), shown)
                self.assertEqual(set(shown), set(range(b.PAGES)))

    def test_breaking_news_goes_first(self):
        for page in range(b.PAGES):
            layout = self.layout(**{f"p{page}": {"first_seen": NOW.isoformat(), "time": NOW.isoformat()}})
            self.assertEqual(b.current_page(layout, NOW), page)

    def test_no_set_is_shown_twice_in_a_row(self):
        hot = self.layout(p1={"first_seen": NOW.isoformat(), "time": NOW.isoformat()})
        for layout in (self.layout(), hot):
            shown = []
            for minute in (0, 2, 10, 27, 52, 80, 105, 131):   # runs drift and bunch up
                shown.append(b.current_page(layout, NOW + timedelta(minutes=minute), shown))
            self.assertTrue(all(x != y for x, y in zip(shown, shown[1:])), shown)
            self.assertEqual(set(shown), set(range(b.PAGES)))


class Gemini(unittest.TestCase):
    def test_falls_back_to_the_next_model(self):
        answers = [b.GeminiError("HTTP 429"), {"stories": []}]
        with mock.patch.object(b, "gemini_call", side_effect=answers) as call:
            self.assertEqual(b.edit_with_gemini("k", [item(1, summary="{odd} braces")], []), [])
        self.assertEqual(call.call_count, 2)

    def test_reads_the_answer_and_skips_thoughts(self):
        body = {"candidates": [{"content": {"parts": [
            {"text": "hmm", "thought": True}, {"text": '{"stories": []}'}]}}]}
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(body).encode()
        with mock.patch("urllib.request.urlopen", return_value=response) as opened:
            self.assertEqual(b.gemini_call("secret", "m", "p"), {"stories": []})
        self.assertNotIn("secret", opened.call_args[0][0].full_url)


if __name__ == "__main__":
    unittest.main()
