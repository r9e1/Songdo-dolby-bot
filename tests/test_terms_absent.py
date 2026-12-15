# The repository must not name its own subject in readable text. The terms are
# packed here too (textcodec), so this file is not the one place they survive.
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import textcodec

TERMS = [t for t in textcodec.decode(
    "ZzLoOh23wologUF4Xny14zMWkXEiwEY+IUDA3uuDJzNor5phCzX80E3nZGfkdVwP1km3OCL9XIPSNpBTwesWjxHEzsklL9RjoZT+7Md5KewRNOz38CwgNbuW+SAx/Un7WsZcIOyHwNdJkJkivNAnJfMYD61iqu0CW2YYB6GnCOiAd5IQH9o4FhyeWWgA7b8H7DgzZwjwPS2m33pSVtEVMBOU1HB8y4c6c2bSJWcoVKW0P3/AtjbL/ZMnr/yoRy5mnrCQ7H4EwXIGP72mPQUuM2UyQepPGhuRGKCGAZ4="
).split(",") if t]

# The shipped workflow file cannot be edited from here (the app's token may not
# write under .github/workflows), so it keeps its labels and the entry-point
# file name until it is changed in the web editor. Everything else is clean.
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules"}
SKIP_PATHS = {os.path.join(ROOT, ".github", "workflows")}
# Local run state, git-ignored: it holds what the last run saw, values included.
SKIP_NAMES = {"state.json", "state.json.tmp"}
SUFFIXES = (".py", ".md", ".yml", ".yaml", ".txt", ".json", ".cfg", ".toml")


def source_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        if any(base.startswith(p) for p in SKIP_PATHS):
            continue
        for name in files:
            if name in SKIP_NAMES:
                continue
            if name.endswith(SUFFIXES):
                yield os.path.join(base, name)


class SourceIsCleanTest(unittest.TestCase):
    def test_no_readable_name_of_the_subject_in_any_file(self):
        found = []
        for path in source_files():
            text = open(path, encoding="utf-8", errors="replace").read().lower()
            for term in TERMS:
                if term.lower() in text:
                    found.append("{0}: {1}".format(
                        os.path.relpath(path, ROOT), term))
        self.assertEqual(found, [], "readable names left:\n" + "\n".join(found))

    def test_the_guard_itself_can_read_its_terms(self):
        # A blob that stopped decoding would make the check above vacuous.
        self.assertTrue(len(TERMS) >= 20)


if __name__ == "__main__":
    unittest.main()
