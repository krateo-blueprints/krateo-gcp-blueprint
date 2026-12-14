#!/usr/bin/env python3
"""Static test of gcp-virtual-machine-stack. Run from the repository root:

    python3 -I blueprints/_stacks/virtual-machine/test/static_test.py

What it proves, with `helm` and PyYAML/jsonschema only (no cluster, no cloud):
  1. every chart/ci/*-values.yaml renders, and the Composition schema accepts it;
  2. every rendered Config Connector resource has the apiVersion/kind the single-resource blueprint of the
     same kind renders, and its spec validates against that blueprint's values.schema.json (which kccgen
     derives from the Config Connector CRD): unknown fields, wrong types and missing required fields fail;
  3. every *Ref names a resource that is in the render (or is an `external` reference), so nothing waits
     forever on a resource that does not exist;
  4. every resource carries the deletion-policy and project annotations; labels the sweeper relies on are
     on the instance, the boot disk and the address;
  5. inputs that must be refused ARE refused (no ssh ranges, zone outside the region, existing network
     without names, sshKeys without keys, bad composition name).
What it can NOT prove is listed in docs/certification-test.md: only a real install can.
"""
import json, os, re, subprocess, sys, tempfile, shutil, glob
import yaml
import jsonschema

HERE = os.path.dirname(os.path.abspath(__file__))
STACK = os.path.dirname(HERE)
CHART = os.path.join(STACK, "chart")
BP = os.path.abspath(os.path.join(STACK, "..", "..", "compute"))
KINDS = {  # rendered kind -> single-resource blueprint dir
    "ComputeInstance": "instance", "ComputeNetwork": "network", "ComputeSubnetwork": "subnetwork",
    "ComputeFirewall": "firewall", "ComputeAddress": "address",
}
failures = []


def fail(msg):
    failures.append(msg)
    print("FAIL", msg)


def stamped_chart(tmp):
    dst = os.path.join(tmp, "chart")
    shutil.copytree(CHART, dst)
    p = os.path.join(dst, "Chart.yaml")
    s = open(p).read().replace("CHART_VERSION", "0.0.0-ci")
    open(p, "w").write(s)
    return dst


def helm(chart, values=None, sets=(), name="vm-ci"):
    cmd = ["helm", "template", name, chart, "--namespace", "ci"]
    if values:
        cmd += ["-f", values]
    for s in sets:
        cmd += ["--set-json", s]
    return subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)


def kind_schema(kind):
    with open(os.path.join(BP, KINDS[kind], "chart", "values.schema.json")) as f:
        return json.load(f)


def kind_apiversion(kind):
    t = os.path.join(BP, KINDS[kind], "chart", "templates")
    for f in os.listdir(t):
        m = re.search(r"^apiVersion:\s*(\S+)\s*$", open(os.path.join(t, f)).read(), re.M)
        if m and f.endswith(".yaml"):
            return m.group(1)


def check_render(label, docs, values_path):
    cc = [d for d in docs if d and d["apiVersion"].startswith("compute.cnrm.cloud.google.com/")]
    kinds = sorted(d["kind"] for d in cc)
    if "ComputeInstance" not in kinds or "ComputeFirewall" not in kinds:
        fail("%s: no ComputeInstance/ComputeFirewall rendered (%s)" % (label, kinds))
    names = {(d["kind"], d["metadata"]["name"]) for d in cc}
    for d in cc:
        k, n = d["kind"], d["metadata"]["name"]
        if k not in KINDS:
            fail("%s: unexpected kind %s" % (label, k)); continue
        if d["apiVersion"] != kind_apiversion(k):
            fail("%s: %s/%s apiVersion %s != single-resource blueprint's %s" % (label, k, n, d["apiVersion"], kind_apiversion(k)))
        spec = dict(d["spec"])
        try:
            jsonschema.validate(spec, {**kind_schema(k), "additionalProperties": False})
        except jsonschema.ValidationError as e:
            fail("%s: %s/%s spec: %s at %s" % (label, k, n, e.message[:200], "/".join(map(str, e.absolute_path))))
        an = d["metadata"].get("annotations", {})
        if an.get("cnrm.cloud.google.com/deletion-policy") != "delete":
            fail("%s: %s/%s lacks deletion-policy: delete" % (label, k, n))
        if not an.get("cnrm.cloud.google.com/project-id"):
            fail("%s: %s/%s lacks project-id" % (label, k, n))
        lab = d["metadata"].get("labels", {})
        if lab.get("krateo-composition") != "vm-ci" or lab.get("managed-by") != "krateo":
            fail("%s: %s/%s lacks the sweeper labels: %r" % (label, k, n, lab))
        for key in lab:
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", key):
                fail("%s: %s/%s label key %r is not a valid Google Cloud label key" % (label, k, n, key))
        if k == "ComputeInstance":
            dl = spec["bootDisk"]["initializeParams"].get("labels", {})
            if dl.get("krateo-composition") != "vm-ci":
                fail("%s: boot disk lacks the sweeper labels" % label)
            if spec.get("deletionProtection") is not False:
                fail("%s: deletionProtection must be false" % label)
        # refs
        def walk(o):
            if isinstance(o, dict):
                for key, v in o.items():
                    if key.endswith("Ref") and isinstance(v, dict) and "name" in v:
                        target = {"networkRef": "ComputeNetwork", "subnetworkRef": "ComputeSubnetwork", "natIpRef": "ComputeAddress"}.get(key)
                        if target is None:
                            fail("%s: %s/%s has a ref %s this test does not know" % (label, k, n, key))
                        elif (target, v["name"]) not in names:
                            fail("%s: %s/%s %s -> %s %s is not rendered" % (label, k, n, key, target, v["name"]))
                    walk(v)
            elif isinstance(o, list):
                for v in o: walk(v)
        walk(spec)
    return {d["kind"]: d for d in cc}


def main():
    if shutil.which("helm") is None:
        print("helm not found"); return 2
    tmp = tempfile.mkdtemp()
    try:
        chart = stamped_chart(tmp)
        ci = sorted(glob.glob(os.path.join(CHART, "ci", "*-values.yaml")))
        if len(ci) < 3:
            fail("expected at least 3 ci values files, found %d" % len(ci))
        got = {}
        for v in ci:
            label = os.path.basename(v)
            r = helm(chart, v)
            if r.returncode:
                fail("%s: helm template failed: %s" % (label, r.stderr.strip()[:300])); continue
            docs = [d for d in yaml.safe_load_all(r.stdout) if d]
            got[label] = check_render(label, docs, v)
            print("ok  ", label, sorted(got[label]))
        # scenario assertions: the files must exercise what they claim to
        e = got.get("existing-network-values.yaml", {})
        if "ComputeNetwork" in e or "ComputeSubnetwork" in e:
            fail("existing mode must not render a network or subnet")
        if e and "external" not in e["ComputeFirewall"]["spec"]["networkRef"]:
            fail("existing mode: firewall must reference the network by external")
        s = got.get("sshkeys-external-ip-values.yaml", {})
        if s:
            if "ComputeAddress" not in s:
                fail("externalIp true must render a ComputeAddress")
            md = {m["key"]: m["value"] for m in s["ComputeInstance"]["spec"]["metadata"]}
            if md.get("enable-oslogin") != "FALSE" or not md.get("ssh-keys", "").startswith("builder:ssh-ed25519 "):
                fail("sshKeys mode metadata wrong: %r" % md)
        d = got.get("default-values.yaml", {})
        if d:
            if "ComputeAddress" in d:
                fail("external IP must be off by default")
            if "accessConfig" in d["ComputeInstance"]["spec"]["networkInterface"][0]:
                fail("no accessConfig (no public IP) by default")
            md = {m["key"]: m["value"] for m in d["ComputeInstance"]["spec"]["metadata"]}
            if md.get("enable-oslogin") != "TRUE":
                fail("OS Login must be the default access")
            if "0.0.0.0/0" in d["ComputeFirewall"]["spec"]["sourceRanges"]:
                fail("firewall must not default to 0.0.0.0/0")
        # the Composition schema must refuse what has no default
        base = os.path.join(CHART, "ci", "default-values.yaml")
        schema = json.load(open(os.path.join(CHART, "values.schema.json")))
        vals = yaml.safe_load(open(base))
        for req in ("projectId", "region", "zone", "firewall"):
            bad = {k: v for k, v in vals.items() if k != req}
            try:
                jsonschema.validate(bad, schema); fail("schema accepted a Composition without %s" % req)
            except jsonschema.ValidationError:
                pass
        for k, v in (("firewall", {"sshSourceRanges": []}), ("bootDisk", {"type": "floppy"}), ("access", {"method": "password"})):
            try:
                jsonschema.validate({**vals, k: v}, schema); fail("schema accepted %s=%r" % (k, v))
            except jsonschema.ValidationError:
                pass
        # negative renders: each must fail with its own reason
        neg = [
            ("zone outside region", ['zone="europe-west4-a"'], "is not in region", "vm-ci"),
            ("no ssh ranges", ['firewall={"sshSourceRanges":[]}'], "minItems", "vm-ci"),
            ("existing without names", ['network={"mode":"existing"}'], "both required", "vm-ci"),
            ("sshKeys without keys", ['access={"method":"sshKeys"}'], "needs at least one key", "vm-ci"),
            ("name starts with a digit", [], "lowercase letters", "9vm"),
            ("long name", [], "at most 50", "a" * 52),
        ]
        for label, sets, want, name in neg:
            r = helm(chart, base, sets, name)
            if r.returncode == 0 or want not in r.stderr:
                fail("negative case %r: expected failure containing %r, got rc=%s %s" % (label, want, r.returncode, r.stderr.strip()[:200]))
            else:
                print("ok   refused:", label)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
