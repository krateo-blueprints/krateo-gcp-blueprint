# Krateo Outcome Stack: Google Cloud virtual machine

One Composition, one working virtual machine. You fill in an install form (project, region, zone,
who may SSH in) and Krateo renders a network, a firewall rule, an optional static external IP and a
Compute Engine instance, all as native [Config Connector](https://cloud.google.com/config-connector/docs/overview)
resources wired with Config Connector's own `*Ref` fields. When the Composition reports Ready, the
machine exists and you can log in. When you delete the Composition, everything it created is
deleted from the project.

This is an *outcome* blueprint: its result is usable from the install form alone, and what it needs
from your environment is declared below rather than discovered by a failure.

> **Try it end to end:** see [quickstart.md](quickstart.md).

![gcp-virtual-machine-stack topology](docs/topology.svg)

## Resources

Names derive from the Composition name (`NAME` below), so two Compositions never collide.

| Resource | Config Connector kind | Wiring | When |
| -------- | --------------------- | ------ | ---- |
| `NAME-net` | `ComputeNetwork` | custom-mode VPC | `network.mode: create` |
| `NAME-subnet` | `ComputeSubnetwork` | `networkRef` to the network | `network.mode: create` |
| `NAME-allow-ssh` | `ComputeFirewall` | `networkRef` to the network; ingress tcp:22 from `firewall.sshSourceRanges` to network tag `NAME-ssh` | always |
| `NAME-ip` | `ComputeAddress` | referenced by the instance's `accessConfig[].natIpRef` | `externalIp: true` |
| `NAME` | `ComputeInstance` | `subnetworkRef`; boot image by family URL (`sourceImageRef`); tag `NAME-ssh` | always |
| `NAME-access` | `ConfigMap` | the commands to log in and read the IPs | always |

Config Connector orders creation itself: a resource waits until what it references is Ready.

With `network.mode: existing` the stack creates no network and no subnet. The instance and the firewall
rule point at yours by name, and the network and subnet are never touched on delete (the firewall rule
the stack added is deleted).

## Inputs

The schema is closed: [`chart/values.schema.json`](chart/values.schema.json). Keys marked required have
no default on purpose.

| Input | Default | Meaning |
| ----- | ------- | ------- |
| `projectId` | required | Project that owns everything |
| `region`, `zone` | required | The zone must belong to the region |
| `machineType` | `e2-small` | |
| `bootImage.project`, `bootImage.family` | `debian-cloud`, `debian-12` | Newest image of the family at creation |
| `bootDisk.sizeGb`, `bootDisk.type` | `20`, `pd-balanced` | |
| `network.mode` | `create` | `create` or `existing` |
| `network.subnetCidr` | `10.10.0.0/24` | mode `create` |
| `network.existingNetwork`, `network.existingSubnetwork` | none | mode `existing`, both required then |
| `firewall.sshSourceRanges` | required | Who may open port 22. No default: `0.0.0.0/0` is only ever what you typed. `35.235.240.0/20` allows only Identity-Aware Proxy tunnelling |
| `access.method` | `oslogin` | `oslogin` (recommended) or `sshKeys` |
| `access.sshKeys` | none | `[{user, publicKey}]`, required for `sshKeys` |
| `externalIp` | `false` | Reserve and attach a static external IPv4 address |
| `shieldedVm` | `true` | Secure Boot, vTPM, integrity monitoring |
| `labels` | none | Extra Google Cloud labels; cannot replace the blueprint's own |

Impossible combinations fail at render time with the reason in the Composition's status (zone outside
the region, `existing` without names, `sshKeys` without keys, a Composition name that is not a valid
Google Cloud name: lowercase letters, digits, hyphens, starts with a letter, at most 50 characters).

## Access

- **OS Login (default).** People sign in with their Google identity. Grant them
  `roles/compute.osLogin` (or `roles/compute.osAdminLogin`) on the project or instance; the stack does
  not manage IAM. Log in with `gcloud compute ssh NAME --project P --zone Z`, adding
  `--tunnel-through-iap` when the firewall range is the IAP range.
- **SSH keys.** The keys you list are written to the instance metadata, and OS Login is switched off
  explicitly so a project-level OS Login setting cannot ignore them.
- With `externalIp: false` the machine has no external address and, with no Cloud NAT, no route to the
  internet: package installs from public mirrors will not work. Use `externalIp: true`, or add Cloud NAT
  to the network yourself.

## Outputs

Krateo has no output convention for stacks today (`aws-vpc-stack` exposes none). What this stack does:

- The ConfigMap `NAME-access` holds the project, zone, access method and ready-to-run commands:
  `sshCommand`, `internalIpCommand` and, with `externalIp`, `externalIpCommand`.
- The IPs themselves exist only after Google Cloud answers, and a chart cannot read them, so they are
  not in the ConfigMap: the commands print them.
- Showing them in the portal would use the Composition status projection (`apiRef` +
  `statusDataTemplate` on the CompositionDefinition, a RESTAction reading the Config Connector objects).
  That is not built here; see the open questions in the pull request.

## Deleting

Every resource carries `cnrm.cloud.google.com/deletion-policy: delete` (Config Connector's default,
written out so the behaviour is visible in the manifest), and the instance sets
`deletionProtection: false`, the boot disk `autoDelete: true`. Deleting the Composition deletes the
instance, the disk, the address, the firewall rule and, in `create` mode, the subnet and network.

Labels on the instance, boot disk and address (`managed-by=krateo`, `krateo-stack=gcp-virtual-machine-stack`,
`krateo-composition=NAME`) let a sweeper find leftovers. Networks, subnets and firewall rules have no
Google Cloud labels; they are found by the `NAME-` name prefix. Only label keys valid in Google Cloud
are used (no `/` or `.`), so the Kubernetes-style `app.kubernetes.io/*` keys are not on these objects.

## Prerequisites

Declared as `Chart.yaml` annotations (`krateo.io/requires-operator`, `krateo.io/requires-crd`,
`krateo.io/requires-gcp-apis`). **Nothing reads them yet**: the portal does not consume them, and the
installer reads only the `requires-<component>` floors it knows. They document the contract and are the
input a future prerequisite check would use.

1. Config Connector installed (`krateo-gcp-configconnector`) with the five kinds above established.
2. Config Connector authenticated to the target project, with roles that can create instances, networks,
   subnets, firewall rules and addresses (for example `roles/compute.admin`), see
   [`../../../docs/authentication.md`](../../../docs/authentication.md).
3. The Compute Engine API (`compute.googleapis.com`) enabled in the project. Config Connector does not
   enable it; without it every resource stays not Ready with the API's error.
4. Krateo `core-provider` installed.

A machine type, image or zone that the project has no quota or access for is only found by Google
Cloud when the instance is created.

## How to install

```sh
kubectl create namespace gcp-virtual-machine-system
kubectl apply -f compositiondefinition.yaml   # publishes the GcpVirtualMachineStack type
kubectl apply -f customform.yaml              # optional: portal card + form
```

```yaml
apiVersion: composition.krateo.io/v0-1-0
kind: GcpVirtualMachineStack
metadata:
  name: demo-vm
  namespace: gcp-virtual-machine-system
spec:
  projectId: my-project
  region: europe-west1
  zone: europe-west1-b
  firewall:
    sshSourceRanges: ["35.235.240.0/20"]
```

## Tests

- Static, on every pull request: [`test/static_test.py`](test/static_test.py), see
  [docs/certification-test.md](docs/certification-test.md) for what it proves and what only a real
  install can prove.
- The chart is built to be installed by digest in a throwaway project, verified and deleted; that CI job
  does not exist yet.
