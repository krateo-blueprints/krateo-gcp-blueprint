#!/usr/bin/env python3
"""Enforce the chart-naming rule for every chart this repository publishes.

Run by .github/workflows/lint.yaml:
  check_chart_names.py --self-test   each rule must reject its bad fixture with its EXACT message
  check_chart_names.py               the real tree

WHY THIS EXISTS. krateo-platformops/installer declares this repository as a retraction source. Its gate
hard-fails EVERY pull request in installer if this repo retracts a chart installer has not declared, and
installer declares the charts by EXPANDING THIS RULE rather than by holding a list. So a chart added here
that breaks the rule silently invalidates their expansion, and the failure surfaces as a hard-fail on an
unrelated PR in another repo. Until this check existed the rule was verified by one measurement only.

THE RULE.
  blueprints/<apigroup>/<kind>/chart/Chart.yaml   ->  name: PREFIX-<apigroup>-<kind>
  unreleased/_stacks/<name>/chart/Chart.yaml      ->  name: PREFIX-<name>-stack   (multi-resource outcome stacks;
                                                      "_stacks" is not an API group, see the AWS repository;
                                                      unreleased/ is outside the release's chart_root: move a stack
                                                      to blueprints/ once it is tested on the real cloud)
  anything else                                   ->  must be in OPERATOR_CHARTS with its exact name
A Chart.yaml at any other path FAILS. It is never skipped: a skip is how this rule rots.
The name is read from `name:` in Chart.yaml with a YAML parser; it is never inferred from a path (the
directory is literally called `chart` for every blueprint chart, so the directory name is useless).

EXCLUDED: vendored dependencies, i.e. a Chart.yaml whose parent directory is named `charts` and whose
grandparent directory is itself a chart (contains a Chart.yaml).
"""
import os
import sys
import tempfile

import yaml

PREFIX = "gcp"
OPERATOR_CHARTS = {
    "operator/krateo-gcp-configconnector/Chart.yaml": "krateo-gcp-configconnector",
    "operator/krateo-gcp-configconnector-crds/Chart.yaml": "krateo-gcp-configconnector-crds",
}
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def find_charts(root):
    """Yield repo-relative (posix) paths of every published Chart.yaml."""
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x != ".git")
        if "Chart.yaml" not in files or d == root:
            continue
        parent = os.path.dirname(d)
        if os.path.basename(parent) == "charts" and os.path.isfile(
            os.path.join(os.path.dirname(parent), "Chart.yaml")
        ):
            continue
        yield os.path.relpath(os.path.join(d, "Chart.yaml"), root).replace(os.sep, "/")


def expected_for(path):
    """Return the expected chart name for path, or None if the path is not covered."""
    parts = path.split("/")
    if len(parts) == 5 and parts[:2] == ["unreleased", "_stacks"] and parts[3] == "chart" and parts[4] == "Chart.yaml":
        return "%s-%s-stack" % (PREFIX, parts[2])
    if len(parts) == 5 and parts[0] == "blueprints" and parts[3] == "chart" and parts[4] == "Chart.yaml":
        return "%s-%s-%s" % (PREFIX, parts[1], parts[2])
    return OPERATOR_CHARTS.get(path)


def check(root):
    """Return (violations, number of charts checked)."""
    violations, n = [], 0
    for path in sorted(find_charts(root)):
        n += 1
        expected = expected_for(path)
        if expected is None:
            violations.append(
                "%s: path not covered by the rule or OPERATOR_CHARTS allowlist (expected name: none, add it "
                "deliberately)" % path
            )
            continue
        try:
            with open(os.path.join(root, path)) as f:
                doc = yaml.safe_load(f)
            actual = doc.get("name") if isinstance(doc, dict) else None
        except (OSError, yaml.YAMLError) as e:
            violations.append("%s: cannot read Chart.yaml (%s)" % (path, type(e).__name__))
            continue
        if actual != expected:
            violations.append("%s: expected name %r, actual name %r" % (path, expected, actual))
    return violations, n


def run(root):
    violations, n = check(root)
    for v in violations:
        print("::error::" + v)
    print("checked %d chart(s), %d violation(s)" % (n, len(violations)))
    if n == 0:
        print("::error::no charts found: a rule that checks nothing passes nothing")
        return 1
    return 1 if violations else 0


def _write(root, rel, content):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(content)


def _good_tree(root):
    _write(root, "blueprints/pubsub.cnrm.cloud.google.com/pubsubtopic/chart/Chart.yaml",
           "name: %s-pubsub.cnrm.cloud.google.com-pubsubtopic\n" % PREFIX)
    for path, name in OPERATOR_CHARTS.items():
        _write(root, path, "name: %s\n" % name)


def self_test():
    ok = True

    def expect(label, root, want):
        """want None: must pass. want list: must fail with exactly those violation lines."""
        nonlocal ok
        v, _ = check(root)
        good = (v == []) if want is None else (v == want)
        print("%s  %s" % ("ok  " if good else "FAIL", label))
        if not good:
            print("      expected: %r\n      got:      %r" % (want, v))
            ok = False
        return good

    # ARM 1: the real tree. If this fails the script (or the measured rule) is wrong, and every failure
    # fixture below would pass vacuously, so halt here.
    if not expect("real tree passes", ROOT, None):
        print("HALT: real tree does not pass; failure fixtures are meaningless")
        return 1
    if check(ROOT)[1] < 2:
        print("HALT: real tree yielded fewer than 2 charts; the walk is broken")
        return 1

    with tempfile.TemporaryDirectory() as t:
        def fresh(name):
            r = os.path.join(t, name)
            _good_tree(r)
            return r

        r = fresh("good")
        expect("synthetic good tree passes", r, None)

        r = fresh("prefix")
        _write(r, "blueprints/a.b/k/chart/Chart.yaml", "name: aws-a.b-k\n")
        expect("wrong prefix fails", r,
               ["blueprints/a.b/k/chart/Chart.yaml: expected name %r, actual name %r" % (PREFIX + "-a.b-k", "aws-a.b-k")])

        r = fresh("stack")
        _write(r, "unreleased/_stacks/virtual-machine/chart/Chart.yaml", "name: %s-virtual-machine-stack\n" % PREFIX)
        expect("stack chart named PREFIX-<name>-stack passes", r, None)

        r = fresh("stackbad")
        _write(r, "unreleased/_stacks/virtual-machine/chart/Chart.yaml", "name: %s-_stacks-virtual-machine\n" % PREFIX)
        expect("stack chart named like a generated one fails", r,
               ["unreleased/_stacks/virtual-machine/chart/Chart.yaml: expected name %r, actual name %r"
                % (PREFIX + "-virtual-machine-stack", PREFIX + "-_stacks-virtual-machine")])

        r = fresh("kind")
        _write(r, "blueprints/a.b/k/chart/Chart.yaml", "name: %s-a.b\n" % PREFIX)
        expect("dropped kind segment fails", r,
               ["blueprints/a.b/k/chart/Chart.yaml: expected name %r, actual name %r" % (PREFIX + "-a.b-k", PREFIX + "-a.b")])

        r = fresh("unexpected")
        _write(r, "extras/thing/Chart.yaml", "name: whatever\n")
        expect("chart at unexpected path fails", r,
               ["extras/thing/Chart.yaml: path not covered by the rule or OPERATOR_CHARTS allowlist "
                "(expected name: none, add it deliberately)"])

        r = fresh("operator")
        first = sorted(OPERATOR_CHARTS)[0]
        _write(r, first, "name: something-else\n")
        expect("operator chart with wrong name fails", r,
               ["%s: expected name %r, actual name %r" % (first, OPERATOR_CHARTS[first], "something-else")])

        r = fresh("vendored")
        _write(r, "operator/%s/charts/dep/Chart.yaml" % first.split("/")[1], "name: upstream-dep\n")
        expect("vendored chart under charts/ is excluded", r, None)

        r = fresh("multi")
        _write(r, "blueprints/a.b/k/chart/Chart.yaml", "name: bad1\n")
        _write(r, "blueprints/c.d/m/chart/Chart.yaml", "name: bad2\n")
        v, _ = check(r)
        good = len(v) == 2
        print("%s  every violation reported, not just the first" % ("ok  " if good else "FAIL"))
        ok = ok and good
    return 0 if ok else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    if len(sys.argv) > 1:
        print("usage: check_chart_names.py [--self-test]")
        sys.exit(2)
    sys.exit(run(ROOT))
