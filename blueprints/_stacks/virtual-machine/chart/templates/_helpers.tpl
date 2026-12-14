{{/*
Kubernetes labels for every resource of the stack. Config Connector copies metadata.labels of the
resources that support Google Cloud labels (the instance and the address) onto the cloud object,
and Google Cloud label keys may not contain "/" or ".". So the stack uses only keys that are valid
on both sides, which makes the cloud resources findable by a sweeper:
  krateo-stack = gcp-virtual-machine-stack     krateo-composition = <composition name>
*/}}
{{- define "gcp-virtual-machine-stack.labels" -}}
managed-by: krateo
krateo-stack: gcp-virtual-machine-stack
krateo-composition: {{ .Release.Name | quote }}
{{- end -}}

{{/*
Labels for the instance, boot disk and address: the blueprint's own, then the user's. The user's
cannot replace the blueprint's (a sweeper must be able to rely on them).
*/}}
{{- define "gcp-virtual-machine-stack.cloudLabels" -}}
{{- $own := dict "managed-by" "krateo" "krateo-stack" "gcp-virtual-machine-stack" "krateo-composition" .Release.Name -}}
{{- $all := merge (deepCopy $own) (.Values.labels | default dict) -}}
{{- toYaml $all -}}
{{- end -}}

{{/* Annotations on every Config Connector resource: project and deletion behaviour. */}}
{{- define "gcp-virtual-machine-stack.annotations" -}}
cnrm.cloud.google.com/project-id: {{ .Values.projectId | quote }}
{{- /* "delete" is Config Connector's default, written out so deleting the Composition visibly deletes the cloud resources. */}}
cnrm.cloud.google.com/deletion-policy: delete
{{- end -}}

{{/* The subnet as a Config Connector ref: by name when this stack created it, by URI when it exists already. */}}
{{- define "gcp-virtual-machine-stack.subnetRef" -}}
{{- if eq .mode "create" }}
name: {{ .subnet }}
{{- else }}
external: {{ printf "projects/%s/regions/%s/subnetworks/%s" .project .region .subnet | quote }}
{{- end }}
{{- end -}}
