# Testing gcp-virtual-machine-stack

## Static (runs on every pull request, no cloud, no cluster)

`test/static_test.py`, with `helm`, PyYAML and jsonschema:

- renders every `chart/ci/*-values.yaml` (smallest input, existing network with Cloud NAT, external IP with ssh keys);
- validates each rendered resource's `spec` against the `values.schema.json` of the single-resource
  blueprint of the same kind, which `tools/kccgen` derives from the Config Connector CRD, with unknown
  fields rejected: wrong field names, types and missing required fields fail;
- checks that every `*Ref` points at a resource in the render;
- checks the deletion-policy and project annotations, the sweeper labels (instance, boot disk, address)
  and that label keys are valid in Google Cloud;
- checks the safe defaults (IAP range only, no external IP, OS Login, no NAT);
- tests every `if/then` of the schema in both directions, and the template's own refusals with the schema off;
- the outputs: the CompositionDefinition's `statusDataTemplate` is run with `jq` over a sample `.api` whose
  `status` is validated against the status schemas of the ComputeInstance and ComputeAddress CRDs
  (`test/fixtures/status-schemas.json`, taken from the Config Connector repository), including the empty
  cases; the RESTAction's paths are evaluated and checked to be label-scoped lists in the composition's
  namespace, and `docs/apiref-rbac.yaml` must equal that read-set.

The `render` job of `lint.yaml` also renders the chart with its schema, and `check_chart_names.py` checks
the chart name.

It cannot prove: that Google Cloud accepts the values (machine type and image exist in that zone, quota),
that the Compute Engine API is enabled, that Config Connector's identity has the roles, that references
resolve in the right order in practice, that Config Connector accepts the labels, that the machine can be
reached, that Ready is truthful, or that deleting the Composition leaves nothing behind.

## Real install (design; not implemented, no CI project yet)

A job in a throwaway project, per release tag, on the exact chart digest:

1. kind cluster, core-provider, Config Connector with Workload Identity Federation from the job to a
   service account that can only act in the throwaway project.
2. Register `oci://ghcr.io/krateo-blueprints/charts/gcp-virtual-machine-stack@sha256:<digest>` as a
   CompositionDefinition; wait for it to be Ready.
3. Create a Composition from `chart/ci/default-values.yaml` with the project and a unique name; wait for
   Ready, and for `status.internalIP` and `status.access` to be filled (the instance waits for the network, subnet and firewall through their refs).
4. Verify the outcome, not the objects: the instance is RUNNING; `gcloud compute ssh --tunnel-through-iap`
   runs a command (IAP; the job's identity needs `roles/iap.tunnelResourceAccessor`), or the serial console shows the boot finishing; the labels are on the instance and disk.
5. Delete the Composition; wait for it to go; then list the project by label `krateo-composition=<name>`
   and by the `<name>-` prefix: the result must be empty.
6. A nightly sweeper deletes anything labelled `krateo-stack=gcp-virtual-machine-stack` older than a few
   hours, and a budget alert guards the project.
7. Record the digest, the result and the time as the evidence for that digest.

Inputs the job needs: project id, a region and zone with quota for `e2-small`, `compute.googleapis.com`
enabled. A run takes a few minutes and costs cents.
