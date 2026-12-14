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
- To log in through IAP with OS Login (the default), your Google user needs `roles/iap.tunnelResourceAccessor` and
  `roles/compute.osLogin` on the project.

## 1. Register the blueprint

```sh
kubectl create namespace gcp-virtual-machine-system
kubectl apply -f restaction.yaml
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
  network:
    cloudNat: true   # optional: lets the machine install packages
EOF
kubectl wait gcpvirtualmachinestack/demo-vm -n gcp-virtual-machine-system --for=condition=Ready --timeout=600s
```

## 3. Log in

The composition's status carries the outputs:

```sh
kubectl get gcpvirtualmachinestack demo-vm -n gcp-virtual-machine-system -o jsonpath='{.status.access}{"\n"}{.status.internalIP}{"\n"}{.status.instanceState}{"\n"}'
# gcloud compute ssh demo-vm --project <project> --zone europe-west1-b --tunnel-through-iap  # IAP tunnel, needs roles/iap.tunnelResourceAccessor; OS Login, needs roles/compute.osLogin or roles/compute.osAdminLogin
```

Run the printed command (the part before `#`). There is no external address: the connection goes through
Identity-Aware Proxy. If `status.internalIP` is empty, the outputs are not wired: check the definition's
`ApiResolved` and `ApiRefRBACComplete` conditions.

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

- Without `network.cloudNat: true` a machine with no external address has no route to the internet.
- Running this against a real project has not been done for this chart yet; the static test is all that
  stands behind it. See [docs/certification-test.md](docs/certification-test.md).
