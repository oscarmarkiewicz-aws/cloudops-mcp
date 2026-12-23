data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  trusted    = length(var.trusted_principal_arns) > 0 ? var.trusted_principal_arns : [data.aws_caller_identity.current.arn]
}

# Trust: principals of this account only, narrowed to the listed principal ARNs.
# No MFA condition: the server runs as a background stdio process and cannot answer an MFA prompt.
data "aws_iam_policy_document" "trust" {
  statement {
    sid     = "AllowOwnAccountPrincipal"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${local.account_id}:root"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:PrincipalArn"
      values   = local.trusted
    }
  }
}

# Exactly the API calls the tools make. No write actions, no wildcards in action names.
data "aws_iam_policy_document" "readonly" {
  statement {
    sid = "IdleResourcesInventoryAndSecurityGroups"
    actions = [
      "ec2:DescribeRegions",
      "ec2:DescribeVolumes",
      "ec2:DescribeSnapshots",
      "ec2:DescribeInstances",
      "ec2:DescribeAddresses",
      "ec2:DescribeNatGateways",
      "ec2:DescribeSecurityGroups",
      "logs:DescribeLogGroups",
      "rds:DescribeDBInstances",
      "lambda:ListFunctions",
      "ecs:ListClusters",
      "elasticloadbalancing:DescribeLoadBalancers",
    ]
    resources = ["*"] # these List/Describe actions do not support resource-level permissions
  }

  statement {
    sid       = "ActiveAlarms"
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = ["*"]
  }

  statement {
    sid       = "CostSummary"
    actions   = ["ce:GetCostAndUsage"]
    resources = ["*"]
  }

  statement {
    sid       = "AccountSecuritySummary"
    actions   = ["iam:GetAccountSummary", "iam:ListUsers"]
    resources = ["*"]
  }

  statement {
    sid       = "UserMfaAndAccessKeys"
    actions   = ["iam:ListMFADevices", "iam:ListAccessKeys"]
    resources = ["arn:${local.partition}:iam::${local.account_id}:user/*"]
  }

  statement {
    sid       = "S3BucketList"
    actions   = ["s3:ListAllMyBuckets", "s3:GetAccountPublicAccessBlock"]
    resources = ["*"]
  }

  statement {
    sid       = "S3BucketPublicAccessBlock"
    actions   = ["s3:GetBucketPublicAccessBlock"]
    resources = ["arn:${local.partition}:s3:::*"]
  }
}

resource "aws_iam_role" "readonly" {
  name                 = var.role_name
  description          = "Read-only role for the cloudops-mcp MCP server"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = var.max_session_duration
}

resource "aws_iam_policy" "readonly" {
  name        = "${var.role_name}-policy"
  description = "Describe/List/Get calls used by the cloudops-mcp tools"
  policy      = data.aws_iam_policy_document.readonly.json
}

resource "aws_iam_role_policy_attachment" "readonly" {
  role       = aws_iam_role.readonly.name
  policy_arn = aws_iam_policy.readonly.arn
}
