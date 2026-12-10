"""OCR 12-10 #7：补笔记那条路的 ❓ 讲解要用调用方给的术语表，别绕回仓库根 glossary.txt。"""
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import main  # noqa: E402


class RebuildGlossary(unittest.TestCase):
    def _run(self, **kw):
        seen = []
        with mock.patch("cloud_translator.load_api_key", return_value="k"), \
             mock.patch("translator.course_term_list", side_effect=lambda gl, c: seen.append(gl) or []), \
             mock.patch("translator.course_title", return_value=""), \
             mock.patch("polish.explain_lost", return_value=["ok"]):
            out = main._rebuild_lost_explain("ECON1", **kw)([{"x": 1}])
        return out, seen

    def test_uses_given_glossary(self):
        out, seen = self._run(glossary="/job/123/glossary.txt")
        self.assertEqual(out, ["ok"])
        self.assertEqual(seen, ["/job/123/glossary.txt"])

    def test_default_is_repo_root(self):
        _, seen = self._run()
        self.assertEqual(pathlib.Path(seen[0]).name, "glossary.txt")
        self.assertEqual(pathlib.Path(seen[0]).parent, pathlib.Path(main.__file__).parent)


if __name__ == "__main__":
    unittest.main()
