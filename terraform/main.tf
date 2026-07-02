# Minimal, cheap, honest-scope EKS POC.
#
# Deliberately pinned to the well-documented v20.x API of terraform-aws-modules/eks
# rather than the newer v21.x (which changed IRSA -> Pod Identity defaults and
# access-entry behavior in July 2025) — under a 36-hour prep window, a known-stable
# API beats chasing the newest breaking change. Bump later at your leisure.

data "aws_availability_zones" "available" {
  state = "available"
}

module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 5.0"

  name = "${var.cluster_name}-vpc"
  cidr = "10.42.0.0/16"

  azs             = slice(data.aws_availability_zones.available.names, 0, 2)
  private_subnets = ["10.42.1.0/24", "10.42.2.0/24"]
  public_subnets  = ["10.42.101.0/24", "10.42.102.0/24"]

  enable_nat_gateway   = true
  single_nat_gateway   = true # one NAT, not one per AZ — cuts POC cost, not a prod pattern
  enable_dns_hostnames = true

  public_subnet_tags = {
    "kubernetes.io/role/elb" = 1
  }
  private_subnet_tags = {
    "kubernetes.io/role/internal-elb" = 1
  }

  tags = {
    Project = "eks-upgrade-poc"
  }
}

module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.0"

  cluster_name    = var.cluster_name
  cluster_version = var.cluster_version

  cluster_endpoint_public_access = true

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  # Grants the IAM identity that runs `terraform apply` cluster-admin via EKS
  # access entries automatically — no manual aws-auth ConfigMap editing needed.
  enable_cluster_creator_admin_permissions = true
  authentication_mode                      = "API"

  # EKS Auto Mode: EKS runs a managed Karpenter + node lifecycle for us, so there
  # is no self-managed node group to patch, drain, or size. We enable only the
  # built-in "system" node pool (on-demand, tainted CriticalAddonsOnly) for core
  # add-ons, and route all real workloads to the custom Spot NodePool below.
  cluster_compute_config = {
    enabled    = true
    node_pools = ["system"]
  }

  tags = {
    Project = "eks-upgrade-poc"
    Purpose = "eks-upgrade-karpenter-auto-spot-node"
  }
}

# Auto Mode ships a managed "default" NodeClass (handles AMI, subnets, security
# groups, and node IAM automatically). Built-in node pools are on-demand only, so
# for Spot we declare our own NodePool that reuses that default NodeClass and
# constrains capacity to spot. Karpenter provisions/consolidates nodes on demand;
# `limits.cpu` is the ceiling that replaces the old max_size knob.
resource "kubectl_manifest" "spot_nodepool" {
  yaml_body = yamlencode({
    apiVersion = "karpenter.sh/v1"
    kind       = "NodePool"
    metadata = {
      name = "spot"
    }
    spec = {
      template = {
        spec = {
          nodeClassRef = {
            group = "eks.amazonaws.com"
            kind  = "NodeClass"
            name  = "default"
          }
          requirements = [
            {
              key      = "karpenter.sh/capacity-type"
              operator = "In"
              values   = ["spot"]
            },
            {
              key      = "eks.amazonaws.com/instance-category"
              operator = "In"
              values   = ["c", "m", "r"]
            },
            {
              key      = "kubernetes.io/arch"
              operator = "In"
              values   = ["amd64"]
            },
          ]
        }
      }
      limits = {
        cpu = var.node_cpu_limit
      }
      disruption = {
        consolidationPolicy = "WhenEmptyOrUnderutilized"
        consolidateAfter    = "30s"
      }
    }
  })

  depends_on = [module.eks]
}
