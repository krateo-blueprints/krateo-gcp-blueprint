// stackcrd generates the Composition CRD of every outcome stack the way core-provider does (plumbing
// crdgen, Managed) and fails on what that generation refuses or silently weakens.
//
//	go run . ../../blueprints/_stacks/*
//
// For each stack directory it reads chart/Chart.yaml (the name, which gives the Kind) and
// chart/values.schema.json (the spec), and prints every warning with its Kind. It fails on:
//   - any generation error (core-provider would give the definition no CRD at all);
//   - a warning that loses or distorts what the schema says: ConstraintDropped, StructureLoosened,
//     AcceptanceNarrowed, DefaultDropped, DefaultContradictsSchema;
//     unless the stack's crdgen-allow.txt lists it, with a reason. ParentDefaulted is only printed.
//
// crdgen-allow.txt, one entry per line: <Kind> <substring of the warning's path or message> | <reason>.
// A line with no reason, or one that matches no warning, fails: an allow-list that outlives its
// warning hides the next one.
package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"github.com/krateo-platformops/plumbing/crdgen"
	"sigs.k8s.io/yaml"
)

var failing = map[crdgen.WarningKind]bool{
	crdgen.KindConstraintDropped:        true,
	crdgen.KindStructureLoosened:        true,
	crdgen.KindAcceptanceNarrowed:       true,
	crdgen.KindDefaultDropped:           true,
	crdgen.KindDefaultContradictsSchema: true,
}

type allow struct {
	kind, match, reason string
	used                bool
}

func readAllow(path string) ([]*allow, error) {
	b, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var out []*allow
	for i, l := range strings.Split(string(b), "\n") {
		l = strings.TrimSpace(l)
		if l == "" || strings.HasPrefix(l, "#") {
			continue
		}
		head, reason, ok := strings.Cut(l, "|")
		reason = strings.TrimSpace(reason)
		f := strings.Fields(head)
		if !ok || reason == "" || len(f) < 2 {
			return nil, fmt.Errorf("%s:%d: want '<Kind> <match> | <reason>' with a reason", path, i+1)
		}
		out = append(out, &allow{kind: f[0], match: strings.Join(f[1:], " "), reason: reason})
	}
	return out, nil
}

func kindOf(chart string) string {
	var b strings.Builder
	for _, p := range strings.Split(chart, "-") {
		if p != "" {
			b.WriteString(strings.ToUpper(p[:1]) + p[1:])
		}
	}
	return b.String()
}

func check(dir string) (bad int, err error) {
	cb, err := os.ReadFile(filepath.Join(dir, "chart", "Chart.yaml"))
	if err != nil {
		return 0, err
	}
	var chart struct{ Name string }
	if err := yaml.Unmarshal(cb, &chart); err != nil || chart.Name == "" {
		return 0, fmt.Errorf("%s: no chart name (%v)", dir, err)
	}
	schema, err := os.ReadFile(filepath.Join(dir, "chart", "values.schema.json"))
	if err != nil {
		return 0, err
	}
	al, err := readAllow(filepath.Join(dir, "crdgen-allow.txt"))
	if err != nil {
		return 0, err
	}
	kind := kindOf(chart.Name)
	_, ws, err := crdgen.GenerateWithDiagnostics(crdgen.Options{
		Group: "composition.krateo.io", Version: "v0-1-0", Kind: kind, SpecSchema: schema, Managed: true,
	})
	fmt.Printf("== %s (Kind %s): %d warning(s)\n", chart.Name, kind, len(ws))
	if err != nil {
		fmt.Printf("ERROR generation refused the schema: %v\n", err)
		return 1, nil
	}
	for _, w := range ws {
		status := "info"
		if failing[w.Kind] {
			status = "FAIL"
			for _, a := range al {
				if a.kind == string(w.Kind) && strings.Contains(w.String(), a.match) {
					a.used, status = true, "allowed ("+a.reason+")"
					break
				}
			}
		}
		if status == "FAIL" {
			bad++
		}
		fmt.Printf("%-5s %s: %s\n", strings.SplitN(status, " ", 2)[0], w.Kind, w.String())
		if strings.HasPrefix(status, "allowed") {
			fmt.Printf("      %s\n", status)
		}
	}
	for _, a := range al {
		if !a.used {
			fmt.Printf("FAIL  crdgen-allow.txt entry matches no warning: %s %s\n", a.kind, a.match)
			bad++
		}
	}
	return bad, nil
}

func main() {
	dirs := os.Args[1:]
	if len(dirs) == 0 {
		fmt.Println("usage: stackcrd <stack dir>...")
		os.Exit(2)
	}
	total := 0
	for _, d := range dirs {
		bad, err := check(d)
		if err != nil {
			fmt.Println("ERROR", err)
			os.Exit(2)
		}
		total += bad
	}
	fmt.Printf("%d stack(s), %d problem(s)\n", len(dirs), total)
	if total > 0 {
		os.Exit(1)
	}
}
