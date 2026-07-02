variable "region" {
  description = "AWS region to deploy the POC cluster into"
  type        = string
  default     = "us-west-2"
}

variable "cluster_name" {
  description = "EKS cluster name"
  type        = string
  default     = "eks-upgrade-poc"
}

variable "cluster_version" {
  description = "Kubernetes minor version to start on. Bump this by one minor version for the live upgrade demo (e.g. 1.35 -> 1.36)."
  type        = string
  default     = "1.35"
}

# EKS Auto Mode provisions and sizes nodes dynamically, so the old
# instance_types / min / max / desired knobs no longer apply. The only ceiling
# we set is the NodePool's total CPU limit (see the spot NodePool in main.tf).
variable "node_cpu_limit" {
  description = "Max total vCPUs the Spot NodePool may provision. Caps blast radius/cost for a short-lived POC."
  type        = string
  default     = "16"
}
