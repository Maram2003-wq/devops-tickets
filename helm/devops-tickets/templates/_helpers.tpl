{{/* Étiquettes communes à tous les objets du chart */}}
{{- define "dt.labels" -}}
app.kubernetes.io/part-of: devops-tickets
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}
