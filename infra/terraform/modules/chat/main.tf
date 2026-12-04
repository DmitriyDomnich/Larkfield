data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  account_id            = data.aws_caller_identity.current.account_id
  region                = data.aws_region.current.region
  inference_profile_arn = "arn:aws:bedrock:${local.region}:${local.account_id}:inference-profile/${var.bedrock_inference_profile_id}"
  foundation_model_id   = join(".", slice(split(".", var.bedrock_inference_profile_id), 1, length(split(".", var.bedrock_inference_profile_id))))
  knowledge_base_arn    = "arn:aws:bedrock:${local.region}:${local.account_id}:knowledge-base/${var.policy_knowledge_base_id}"
}

resource "aws_dynamodb_table" "chat" {
  name                        = "${var.project_name}-chat"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "claim_id"
  range_key                   = "sk"
  deletion_protection_enabled = var.deletion_protection

  attribute {
    name = "claim_id"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  point_in_time_recovery {
    enabled                 = true
    recovery_period_in_days = 35
  }
}

resource "aws_iam_policy" "api" {
  name = "${var.project_name}-api-chat"
  path = var.iam_path
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadWriteTranscripts"
        Effect   = "Allow"
        Action   = ["dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.chat.arn
      },
      {
        Sid      = "SearchPolicyKnowledgeBase"
        Effect   = "Allow"
        Action   = "bedrock:Retrieve"
        Resource = local.knowledge_base_arn
      },
      {
        Sid      = "StreamFromInferenceProfile"
        Effect   = "Allow"
        Action   = "bedrock:InvokeModelWithResponseStream"
        Resource = local.inference_profile_arn
      },
      {
        Sid      = "StreamFromModelThroughProfile"
        Effect   = "Allow"
        Action   = "bedrock:InvokeModelWithResponseStream"
        Resource = "arn:aws:bedrock:*::foundation-model/${local.foundation_model_id}"
        Condition = {
          StringEquals = { "bedrock:InferenceProfileArn" = local.inference_profile_arn }
        }
      },
    ]
  })
}
