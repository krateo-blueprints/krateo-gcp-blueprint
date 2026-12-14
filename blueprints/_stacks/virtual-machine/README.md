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
| `NAME-internal-ip` | `ComputeAddress` (INTERNAL) | `subnetworkRef`; used by the instance as `networkIpRef` | always |
| `NAME-allow-ssh` | `ComputeFirewall` | `networkRef`; ingress tcp:22 from the allowed ranges to network tag `NAME-ssh` | always |
| `NAME-ip` | `ComputeAddress` (EXTERNAL) | the instance's `accessConfig[].natIpRef` | `access.mode: externalIp` |
| `NAME-router`, `NAME-nat` | `ComputeRouter`, `ComputeRouterNAT` | router `networkRef`; NAT `routerRef` and only this stack's subnet | `network.cloudNat: true` |
| `NAME` | `ComputeInstance` | `subnetworkRef`, `networkIpRef`; boot image by family URL (`sourceImageRef`); tag `NAME-ssh` | always |

Config Connector orders creation itself: a resource waits until what it references is Ready. The
internal address is reserved on purpose: a `ComputeInstance` has no IP in its status, a
`ComputeAddress` has (`status.observedState.address`), so the outputs can read it.

With `network.mode: existing` the stack creates no network and no subnet. Everything points at yours
by name, and the network and subnet are never touched on delete (the firewall rule, addresses, router
and NAT the stack added are deleted).

## Inputs

The schema is [`chart/values.schema.json`](chart/values.schema.json). Keys marked required have no
default on purpose.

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
| `network.cloudNat` | `false` | Cloud Router and Cloud NAT so a machine without an external address can reach the internet |
| `access.mode` | `iap` | `iap` or `externalIp`, see Access |
| `access.sshSourceRanges` | none | Extra ranges allowed on port 22. **Required for mode `externalIp`**, no default: `0.0.0.0/0` is only ever what you typed |
| `login.method` | `oslogin` | `oslogin` (recommended) or `sshKeys` |
| `login.sshKeys` | none | `[{user, publicKey}]`, required for method `sshKeys` |
| `shieldedVm` | `true` | Secure Boot, vTPM, integrity monitoring |
| `labels` | none | Extra Google Cloud labels; cannot replace the blueprint's own |

The conditional rules (`access.mode: externalIp` needs `access.sshSourceRanges`, `login.method: sshKeys`
needs `login.sshKeys`, `network.mode: existing` needs both names) are `if/then` in the schema, and again as
`fail` checks in the template. Each `if/then` sits on the object that holds both the discriminator and the
dependent field, because that is the only shape core-provider's crdgen turns into a CEL rule on the
Composition CRD; `tools/stackcrd` generates the CRD the way core-provider does and fails the build if any
constraint is dropped. The template checks stay as the second line of defence. A Composition name that is
not a valid Google Cloud name (lowercase letters, digits, hyphens, starts with a letter, at most 50
characters) is refused by the template.

## Access

There are two ways to reach the machine, and the default works out of the box:

- **`iap` (default).** The machine has no external address. The firewall allows
  `35.235.240.0/20`, the range Identity-Aware Proxy connects from, on tcp:22 (plus any
  `access.sshSourceRanges` you add, for example a VPN range). People need
  `roles/iap.tunnelResourceAccessor` and connect with
  `gcloud compute ssh NAME --project P --zone Z --tunnel-through-iap`. `access.sshSourceRanges` is
  not required.
- **`externalIp`.** A static external address is attached, and `firewall.sshSourceRanges` is required:
  only those ranges can reach port 22.

Independently, **`login.method`** says who is allowed in: `oslogin` (default) uses Google identities
granted `roles/compute.osLogin` (or `roles/compute.osAdminLogin`), with no keys to manage; `sshKeys`
installs the public keys you list and turns OS Login off explicitly, so a project-level OS Login
setting cannot ignore them. The stack does not manage IAM.

A machine without an external address has no route to the internet. Set `network.cloudNat: true` for
package installs: it adds a Cloud Router and Cloud NAT limited to this stack's subnet. NAT is billed by
Google Cloud per hour and per GB. With `network.mode: existing` every machine in that subnet gets the
egress, not only this one.

## Outputs

The composition's `status` shows, once the Config Connector objects exist:

| Status field | Content |
| ------------ | ------- |
| `internalIP` | The reserved internal address |
| `externalIP` | The external address; empty unless `access.mode` is `externalIp` |
| `instanceState` | The instance's Google Cloud status, for example `RUNNING` |
| `access` | The login command and the IAM roles it needs, from the inputs |

How: `restaction.yaml` is a RESTAction with no source code that lists the composition's
`ComputeInstance` and `ComputeAddress` objects through the Kubernetes API (selected by the label
`krateo-composition=NAME`). `compositiondefinition.yaml` points at it with `spec.apiRef` and projects
the result with `spec.statusDataTemplate`. core-provider resolves it on every reconcile under the
composition controller's own identity and, with `apiRefRBAC` on (the default), generates the read RBAC
from the RESTAction's read-set (`list` on those two kinds in the composition's namespace).
[`docs/apiref-rbac.yaml`](docs/apiref-rbac.yaml) is the manual form for a cluster with it off.

Apply `restaction.yaml` together with `compositiondefinition.yaml`, in the same namespace. It is not
inside the chart: the CompositionDefinition names it by a fixed name and namespace, while the chart is
rendered once per Composition, in each Composition's namespace.

## Deleting

Every resource carries `cnrm.cloud.google.com/deletion-policy: delete` (Config Connector's default,
written out so the behaviour is visible in the manifest), and the instance sets
`deletionProtection: false`, the boot disk `autoDelete: true`. Deleting the Composition deletes the
instance, the disk, the addresses, the firewall rule, the router and NAT and, in `create` mode, the
subnet and network.

Labels on the instance, boot disk and addresses (`managed-by=krateo`, `krateo-stack=gcp-virtual-machine-stack`,
`krateo-composition=NAME`) let a sweeper find leftovers. Networks, subnets, firewall rules, routers and NATs
have no Google Cloud labels; they are found by the `NAME-` name prefix. Only label keys valid in Google Cloud
are used (no `/` or `.`), so the Kubernetes-style `app.kubernetes.io/*` keys are not on these objects.

## Prerequisites

Declared as `Chart.yaml` annotations (`krateo.io/requires-operator`, `krateo.io/requires-crd` (now incl. router and NAT),
`krateo.io/requires-gcp-apis`). **Nothing reads them yet**: the portal does not consume them, and the
installer reads only the `requires-<component>` floors it knows. They document the contract and are the
input a future prerequisite check would use.

1. Config Connector installed (`krateo-gcp-configconnector`) with the kinds above established.
2. Config Connector authenticated to the target project, with roles that can create instances, networks,
   subnets, firewall rules, addresses and routers (for example `roles/compute.admin`), see
   [`../../../docs/authentication.md`](../../../docs/authentication.md).
3. The Compute Engine API (`compute.googleapis.com`) enabled in the project. Config Connector does not
   enable it; without it every resource stays not Ready with the API's error.
4. Krateo `core-provider` installed.

A machine type, image or zone that the project has no quota or access for is only found by Google
Cloud when the instance is created.

## How to install

```sh
kubectl create namespace gcp-virtual-machine-system
kubectl apply -f restaction.yaml              # the outputs' RESTAction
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
```

Three required values; the rest is IAP access, OS Login, a new network, no external address.

## Tests

- Static, on every pull request: [`test/static_test.py`](test/static_test.py), see
  [docs/certification-test.md](docs/certification-test.md) for what it proves and what only a real
  install can prove.
- The chart is built to be installed by digest in a throwaway project, verified and deleted; that CI job
  does not exist yet.
