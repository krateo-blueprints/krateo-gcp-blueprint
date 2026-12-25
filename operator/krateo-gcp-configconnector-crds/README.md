# Definitions of the Google Config Connector operator

The definitions (CRDs) that `krateo-gcp-configconnector` needs, from Config Connector **1.158.0**. Install this blueprint before the operator.

- **Once per cluster.** A second installation is refused, and the message says where to look for the first one.
- **Deleting it removes the definitions.** Delete the operator first.
- Definitions that are there already and belong to no Helm release: Krateo takes them over. With Helm, add `--take-ownership`.
