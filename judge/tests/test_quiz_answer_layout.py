from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from judge.views.quiz_paper import _inline_blanks


class AnswerLayoutTest(SimpleTestCase):
    def test_fraction_inputs_keep_order_values_and_labels(self):
        html, inline = _inline_blanks(
            "<p>Điền ([[1]])/([[2]]) kg và [[3]] m.</p>", 3, ["7", "12", "5"]
        )
        self.assertTrue(inline)
        tree = BeautifulSoup(html, "html.parser")
        self.assertEqual(len(tree.select(".paper-answer-fraction")), 1)
        fields = tree.select("input")
        self.assertEqual([f["data-blank-index"] for f in fields], ["1", "2", "3"])
        self.assertEqual([f["value"] for f in fields], ["7", "12", "5"])
        self.assertEqual(
            [f["aria-label"] for f in fields], ["Tử số, ô 1", "Mẫu số, ô 2", "Ô 3"]
        )
        self.assertIn("kg và", tree.get_text())

    def test_ordinary_blanks_and_html_are_not_misinterpreted(self):
        html, inline = _inline_blanks(
            '<p title="[[1]]">[[1]] &lt; 3 / 4</p>', 1, ['"><script>x</script>']
        )
        self.assertTrue(inline)
        tree = BeautifulSoup(html, "html.parser")
        self.assertFalse(tree.select(".paper-answer-fraction,script"))
        self.assertEqual(tree.input["value"], '"><script>x</script>')
        self.assertEqual(tree.p["title"], "[[1]]")

    def test_incomplete_duplicate_or_code_markers_use_existing_fallback(self):
        for html in ("[[1]] [[1]]", "([[1]])/([[3]])", "<pre><code>[[1]]</code></pre>"):
            result, inline = _inline_blanks(html, 2, [])
            self.assertFalse(inline)
            self.assertEqual(result, html)
