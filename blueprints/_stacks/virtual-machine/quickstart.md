# Quickstart: a virtual machine on Google Cloud

Create one Compute Engine instance through Krateo. Use a project you can throw away.

## Prerequisites

- A cluster with Krateo `core-provider` and Config Connector (`krateo-gcp-configconnector`) installed and
  authenticated to the project, see [`../../../docs/installing-controllers.md`](../../../docs/installing-controllers.md)
  and [`../../../docs/authentication.md`](../../../docs/authentication.md).
- The Compute Engine API enabled in the project:

  ```sh
  gcloud services enable compute.googleapis.com --project <project>
  ```
- To log in with OS Login, your Google user needs `roles/compute.osLogin` on the project.

## 1. Register the blueprint

```sh
kubectl create namespace gcp-virtual-machine-system
kubectl apply -f compositiondefinition.yaml
kubectl wait compositiondefinition/gcp-virtual-machine-stack -n gcp-virtual-machine-system \
  --for=condition=Ready --timeout=300s
```

The file pins a chart version; use the one you want to install. This publishes
`GcpVirtualMachineStack` (`composition.krateo.io/v0-1-0`, plural `gcpvirtualmachinestacks`).

## 2. Create the machine

```sh
kubectl apply -f - <<'EOF'
apiVersion: composition.krateo.io/v0-1-0
kind: GcpVirtualMachineStack
metadata:
  name: demo-vm
  namespace: gcp-virtual-machine-system
spec:
  projectId: <project>
  region: europe-west1
  zone: europe-west1-b
  firewall:
    sshSourceRanges: ["35.235.240.0/20"]
EOF
kubectl wait gcpvirtualmachinestack/demo-vm -n gcp-virtual-machine-system --for=condition=Ready --timeout=600s
```

## 3. Log in

```sh
kubectl get configmap demo-vm-access -n gcp-virtual-machine-system -o jsonpath='{.data.sshCommand}'
# gcloud compute ssh demo-vm --project <project> --zone europe-west1-b --tunnel-through-iap
```

Run the printed command. `internalIpCommand` prints the internal address the same way.

## 4. Check what exists

```sh
kubectl get computenetwork,computesubnetwork,computefirewall,computeinstance -n gcp-virtual-machine-system
gcloud compute instances list --project <project> --filter="labels.krateo-composition=demo-vm"
```

## 5. Clean up

```sh
kubectl delete gcpvirtualmachinestack demo-vm -n gcp-virtual-machine-system
gcloud compute instances list --project <project> --filter="labels.krateo-composition=demo-vm"   # empty
gcloud compute networks list --project <project> --filter="name~^demo-vm-"                        # empty
```

## Limits

- Without `externalIp: true` the machine has no route to the internet (no Cloud NAT).
- Running this against a real project has not been done for this chart yet; the static test is all that
  stands behind it. See [docs/certification-test.md](docs/certification-test.md).
