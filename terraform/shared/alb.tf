# Shared load balancer. Each deployment adds its own listener and target group
# on its own port, so one balancer serves all of them.

module "alb" {
  source  = "terraform-aws-modules/alb/aws"
  version = "~> 9.0"

  name               = local.prefix
  load_balancer_type = "application"

  vpc_id  = var.vpc_id
  subnets = var.public_subnet_ids

  enable_deletion_protection = false

  # Agent responses stream with long gaps between chunks while tools run; the
  # 60s default closes the connection mid-response.
  idle_timeout = var.alb_idle_timeout

  # Ephemeral deployments: the whole port range, open to anyone, opened once
  # rather than a rule per deployment. GOLD reaches them from GitHub runners.
  #
  # Long-lived environments: only from this VPC's NAT gateways, which is how
  # the EKS ingress proxy reaches them. Their traffic carries users' tokens
  # over plain HTTP, so it is not open to the internet.
  security_group_ingress_rules = merge(
    {
      ephemeral_envs = {
        from_port   = var.env_listener_port_min
        to_port     = var.env_listener_port_max
        ip_protocol = "tcp"
        cidr_ipv4   = "0.0.0.0/0"
        description = "Ephemeral deployment listeners"
      }
    },
    {
      for pair in setproduct(var.private_listener_ports, sort(values(data.aws_nat_gateway.vpc)[*].public_ip)) :
      "private_${pair[0]}_${replace(pair[1], ".", "_")}" => {
        from_port   = pair[0]
        to_port     = pair[0]
        ip_protocol = "tcp"
        cidr_ipv4   = "${pair[1]}/32"
        description = "Long-lived environment listener, from the VPC's NAT gateway"
      }
    },
  )

  security_group_egress_rules = {
    all = {
      ip_protocol = "-1"
      cidr_ipv4   = data.aws_vpc.selected.cidr_block
    }
  }

  tags = local.tags
}
