#!/usr/bin/env python3
"""Static test of gcp-virtual-machine-stack. Run from the repository root:

    python3 -I unreleased/_stacks/virtual-machine/test/static_test.py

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
BP = os.path.abspath(os.path.join(STACK, "..", "..", "..", "blueprints", "compute"))
KINDS = {  # rendered kind -> single-resource blueprint dir
    "ComputeInstance": "instance", "ComputeNetwork": "network", "ComputeSubnetwork": "subnetwork",
    "ComputeFirewall": "firewall", "ComputeAddress": "address", "ComputeRouter": "router",
    "ComputeRouterNAT": "routernat",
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


def schema_accepts(schema, values):
    try:
        jsonschema.Draft7Validator(schema).validate(values)
        return True
    except jsonschema.ValidationError:
        return False


def helm(chart, values=None, sets=(), name="vm-ci", skip_schema=False):
    cmd = ["helm", "template", name, chart, "--namespace", "ci"]
    if skip_schema:
        cmd.append("--skip-schema-validation")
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
                        if v.get("kind") not in (None, "ComputeAddress"):
                            fail("%s: %s/%s %s has kind %s" % (label, k, n, key, v["kind"]))
                        target = {"networkRef": "ComputeNetwork", "subnetworkRef": "ComputeSubnetwork", "natIpRef": "ComputeAddress",
                                                               "networkIpRef": "ComputeAddress", "routerRef": "ComputeRouter"}.get(key)
                        if target is None:
                            fail("%s: %s/%s has a ref %s this test does not know" % (label, k, n, key))
                        elif (target, v["name"]) not in names:
                            fail("%s: %s/%s %s -> %s %s is not rendered" % (label, k, n, key, target, v["name"]))
                    walk(v)
            elif isinstance(o, list):
                for v in o: walk(v)
        walk(spec)
    return {d["kind"]: d for d in cc}


def jq(expr, root):
    """Evaluate a ${ jq } expression the way the projection does: over `root`, without the wrapper."""
    m = re.fullmatch(r"\s*\$\{(.*)\}\s*", expr, re.S)
    if not m:
        raise ValueError("not a ${ } expression: %r" % expr)
    r = subprocess.run(["jq", "-c", m.group(1)], input=json.dumps(root), capture_output=True, text=True)
    if r.returncode:
        raise ValueError("jq failed: %s" % r.stderr.strip())
    return [json.loads(l) for l in r.stdout.splitlines()]


def check_outputs():
    """The outputs: CompositionDefinition apiRef + statusDataTemplate, and the RESTAction it points at."""
    if shutil.which("jq") is None:
        fail("jq not found"); return
    cd = yaml.safe_load(open(os.path.join(STACK, "compositiondefinition.yaml")))
    cd2 = yaml.safe_load(open(os.path.join(CHART, "compositiondefinition.yaml")))
    if cd != cd2:
        fail("compositiondefinition.yaml and chart/compositiondefinition.yaml differ")
    ra = yaml.safe_load(open(os.path.join(STACK, "restaction.yaml")))
    ref = cd["spec"].get("apiRef", {})
    if (ref.get("name"), ref.get("namespace")) != (ra["metadata"]["name"], ra["metadata"]["namespace"]):
        fail("apiRef %r does not name the RESTAction %s/%s" % (ref, ra["metadata"]["namespace"], ra["metadata"]["name"]))
    if cd["metadata"]["namespace"] != ra["metadata"]["namespace"]:
        fail("the RESTAction must live in the CompositionDefinition's namespace")
    if any("endpointRef" in a for a in ra["spec"]["api"]):
        fail("the RESTAction must read in-cluster as the controller's identity: no endpointRef")
    # the read-set the RESTAction declares, from its evaluated paths
    extras = {"compositionName": "vm-ci", "compositionNamespace": "ci"}
    plural_read = set()
    stages = {}
    for a in ra["spec"]["api"]:
        path = jq(a["path"], extras)[0]
        m = re.fullmatch(r"/apis/compute\.cnrm\.cloud\.google\.com/v1beta1/namespaces/ci/([a-z]+)\?labelSelector=krateo-composition%3Dvm-ci", path)
        if not m:
            fail("stage %s path %r is not a label-scoped list of one Config Connector kind in the composition's namespace" % (a["name"], path))
            continue
        plural_read.add(m.group(1)); stages[a["name"]] = m.group(1)
    rbac = [d for d in yaml.safe_load_all(open(os.path.join(STACK, "docs", "apiref-rbac.yaml"))) if d]
    rule = [d for d in rbac if d["kind"] == "ClusterRole"][0]["rules"][0]
    if set(rule["resources"]) != plural_read or rule["verbs"] != ["list"]:
        fail("docs/apiref-rbac.yaml %r does not match the RESTAction read-set %r (list)" % (rule, sorted(plural_read)))
    # the projections, over a sample whose shape is validated against the CRDs' status schemas
    sch = json.load(open(os.path.join(HERE, "fixtures", "status-schemas.json")))["schemas"]
    sample = json.load(open(os.path.join(HERE, "fixtures", "sample-status.json")))
    for key, kind in (("instances", "ComputeInstance"), ("addresses", "ComputeAddress")):
        for it in sample[key]["items"]:
            try:
                jsonschema.validate(it["status"], sch[it["kind"]])
            except jsonschema.ValidationError as e:
                fail("sample %s status does not fit the CRD status schema: %s" % (it["kind"], e.message[:150]))
    proj = {p["forPath"]: p for p in cd["spec"]["statusDataTemplate"]}
    if set(proj) != {"internalIP", "externalIP", "instanceState", "access"}:
        fail("unexpected projections: %s" % sorted(proj))
    for p in proj.values():
        if p.get("type") != "string":
            fail("%s must pin type string" % p["forPath"])
    def root(spec, api):
        return {"self": {"metadata": {"name": "vm-ci"}}, "spec": spec, "api": api}
    base_spec = {"projectId": "p1", "zone": "europe-west1-b"}
    def one(path, spec, api):
        out = jq(proj[path]["expression"], root(spec, api))
        if len(out) != 1:
            fail("%s produced %d outputs; an empty result would leave the field stale" % (path, len(out)))
            return None
        return out[0]
    cases = [
        ("internalIP", base_spec, sample, "10.10.0.2"),
        ("externalIP", {**base_spec, "access": {"mode": "externalIp"}}, sample, "203.0.113.10"),
        ("instanceState", base_spec, sample, "RUNNING"),
        # nothing created yet, or no external address: a string, not an absent field
        ("internalIP", base_spec, {"instances": {"items": []}, "addresses": {"items": []}}, ""),
        ("externalIP", base_spec, {"instances": sample["instances"], "addresses": {"items": [sample["addresses"]["items"][0]]}}, ""),
        ("instanceState", base_spec, {"instances": {"items": []}, "addresses": {"items": []}}, ""),
        ("internalIP", base_spec, {"instances": {"items": []}, "addresses": {}}, ""),
    ]
    for path, spec, api, want in cases:
        got = one(path, spec, api)
        if got != want:
            fail("projection %s: got %r, want %r" % (path, got, want))
    acc = lambda spec: one("access", spec, sample)
    a1 = acc(base_spec)
    if not (a1.startswith("gcloud compute ssh vm-ci --project p1 --zone europe-west1-b --tunnel-through-iap") and "roles/iap.tunnelResourceAccessor" in a1 and "roles/compute.osLogin" in a1):
        fail("access hint for iap + OS Login wrong: %r" % a1)
    a2 = acc({**base_spec, "access": {"mode": "externalIp"}, "login": {"method": "sshKeys"}})
    if "--tunnel-through-iap" in a2 or "SSH key login" not in a2 or "iap" in a2.lower():
        fail("access hint for externalIp + sshKeys wrong: %r" % a2)
    print("ok   outputs: %d projections, RESTAction read-set %s" % (len(proj), sorted(plural_read)))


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
        if e:
            if "external" not in e["ComputeFirewall"]["spec"]["networkRef"]:
                fail("existing mode: firewall must reference the network by external")
            if "ComputeRouterNAT" not in e or "ComputeRouter" not in e:
                fail("cloudNat true must render a router and a NAT")
            else:
                nat = e["ComputeRouterNAT"]["spec"]
                if nat["sourceSubnetworkIpRangesToNat"] != "LIST_OF_SUBNETWORKS" or "external" not in nat["subnetwork"][0]["subnetworkRef"]:
                    fail("NAT must be limited to the stack's own subnet")
        x = got.get("external-ip-sshkeys-values.yaml", {})
        if x:
            if "ComputeRouter" in x or "ComputeRouterNAT" in x:
                fail("cloud NAT must be off unless asked")
            ni = x["ComputeInstance"]["spec"]["networkInterface"][0]
            if ni.get("accessConfig", [{}])[0].get("natIpRef", {}).get("name") != "vm-ci-ip":
                fail("externalIp mode: the instance must attach the external address")
            md = {m["key"]: m["value"] for m in x["ComputeInstance"]["spec"]["metadata"]}
            if md.get("enable-oslogin") != "FALSE" or not md.get("ssh-keys", "").startswith("builder:ssh-ed25519 "):
                fail("sshKeys login metadata wrong: %r" % md)
            if x["ComputeFirewall"]["spec"]["sourceRanges"] != ["198.51.100.7/32"]:
                fail("externalIp mode: the firewall must allow exactly the listed ranges, got %r" % x["ComputeFirewall"]["spec"]["sourceRanges"])
        d = got.get("default-values.yaml", {})
        if d:
            ni = d["ComputeInstance"]["spec"]["networkInterface"][0]
            if "accessConfig" in ni:
                fail("no external address by default")
            if ni["networkIpRef"] != {"kind": "ComputeAddress", "name": "vm-ci-internal-ip"}:
                fail("the instance must use the reserved internal address: %r" % ni["networkIpRef"])
            if d["ComputeFirewall"]["spec"]["sourceRanges"] != ["35.235.240.0/20"]:
                fail("default (iap) firewall must allow exactly the IAP range, got %r" % d["ComputeFirewall"]["spec"]["sourceRanges"])
            if "ComputeRouter" in d:
                fail("cloud NAT must be off by default")
            md = {m["key"]: m["value"] for m in d["ComputeInstance"]["spec"]["metadata"]}
            if md.get("enable-oslogin") != "TRUE":
                fail("OS Login must be the default login")
        # values.yaml IS the CRD default wherever the schema declares one: the two must not disagree
        sch0 = json.load(open(os.path.join(CHART, "values.schema.json")))
        vy = yaml.safe_load(open(os.path.join(CHART, "values.yaml")))
        def defaults(node, val, path=""):
            for k, sub in node.get("properties", {}).items():
                if "default" in sub and k in val and val[k] != sub["default"]:
                    fail("values.yaml %s%s = %r but the schema default is %r" % (path, k, val[k], sub["default"]))
                if sub.get("type") == "object" and isinstance(val.get(k), dict):
                    defaults(sub, val[k], path + k + ".")
        defaults(sch0, vy)
        # the Composition schema: what has no default is required, and each conditional is enforced
        base = os.path.join(CHART, "ci", "default-values.yaml")
        schema = json.load(open(os.path.join(CHART, "values.schema.json")))
        vals = yaml.safe_load(open(base))
        for req in ("projectId", "region", "zone"):
            bad = {k: v for k, v in vals.items() if k != req}
            if schema_accepts(schema, bad):
                fail("schema accepted a Composition without %s" % req)
        ssh = {"user": "u", "publicKey": "ssh-ed25519 AAAAexample"}
        cases = [  # (label, extra keys, should the schema accept it)
            ("iap needs no source ranges", {}, True),
            ("explicit iap, no firewall", {"access": {"mode": "iap"}}, True),
            ("externalIp without ranges", {"access": {"mode": "externalIp"}}, False),
            ("externalIp with empty ranges", {"access": {"mode": "externalIp", "sshSourceRanges": []}}, False),
            ("externalIp with ranges", {"access": {"mode": "externalIp", "sshSourceRanges": ["198.51.100.0/24"]}}, True),
            ("unknown access mode", {"access": {"mode": "vpn"}}, False),
            ("sshKeys without keys", {"login": {"method": "sshKeys"}}, False),
            ("sshKeys with empty keys", {"login": {"method": "sshKeys", "sshKeys": []}}, False),
            ("sshKeys with a key", {"login": {"method": "sshKeys", "sshKeys": [ssh]}}, True),
            ("existing without names", {"network": {"mode": "existing"}}, False),
            ("existing with empty names", {"network": {"mode": "existing", "existingNetwork": "", "existingSubnetwork": ""}}, False),
            ("existing with names", {"network": {"mode": "existing", "existingNetwork": "n", "existingSubnetwork": "s"}}, True),
            ("unknown disk type", {"bootDisk": {"type": "floppy"}}, False),
        ]
        for label, extra, want in cases:
            got_ok = schema_accepts(schema, {**vals, **extra})
            if got_ok != want:
                fail("schema case %r: accepted=%s, want %s" % (label, got_ok, want))
            else:
                print("ok   schema %s %s" % ("accepts" if want else "refuses", label))
        # helm itself enforces the schema at render time
        r = helm(chart, base, ['access={"mode":"externalIp"}'])
        if r.returncode == 0:
            fail("helm rendered externalIp without source ranges")
        # the template's own checks (a second line of defence: a CRD generator may drop if/then), with the schema off
        neg = [
            ("zone outside region", ['zone="europe-west4-a"'], "is not in region", "vm-ci"),
            ("externalIp without ranges", ['access={"mode":"externalIp"}'], "access.sshSourceRanges is required", "vm-ci"),
            ("unknown access mode", ['access={"mode":"vpn"}'], "access.mode must be", "vm-ci"),
            ("existing without names", ['network={"mode":"existing"}'], "both required", "vm-ci"),
            ("sshKeys without keys", ['login={"method":"sshKeys"}'], "needs at least one key", "vm-ci"),
            ("name starts with a digit", [], "lowercase letters", "9vm"),
            ("long name", [], "at most 50", "a" * 52),
        ]
        for label, sets, want, name in neg:
            r = helm(chart, base, sets, name, skip_schema=True)
            if r.returncode == 0 or want not in r.stderr:
                fail("template check %r: expected failure containing %r, got rc=%s %s" % (label, want, r.returncode, r.stderr.strip()[:200]))
            else:
                print("ok   template refuses:", label)
        check_outputs()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
