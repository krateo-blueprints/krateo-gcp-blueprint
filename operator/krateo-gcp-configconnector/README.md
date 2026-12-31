# Google Config Connector operator

Installs [Config Connector](https://cloud.google.com/config-connector/docs/overview) **1.158.0**, Google's operator for creating Google Cloud
resources from Kubernetes. The Google Cloud blueprints need it.

## What must exist first
- The blueprint `krateo-gcp-configconnector-crds`
- An identity in Google Cloud: a service account key in a Secret, or Workload Identity

## Once per cluster
A second installation is refused, and the message says where to look for the first one. The same happens if Config Connector was installed by hand or by GKE.

## Delete it
Delete every Google Cloud resource made with it first. Then delete this blueprint, and `krateo-gcp-configconnector-crds` last.
