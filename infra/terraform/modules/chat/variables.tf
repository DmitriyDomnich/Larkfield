variable "project_name" {
  type = string
}

variable "bedrock_inference_profile_id" {
  description = "Cross-Region inference profile the chat agent calls (REVIEW_MODEL_ID)."
  type        = string
}

variable "policy_knowledge_base_id" {
  description = "The `clause` knowledge base the chat agent searches (POLICY_KB_ID)."
  type        = string
}

variable "deletion_protection" {
  description = "Keeps the transcripts table from being deleted by a destroy."
  type        = bool
}

variable "iam_path" {
  description = "IAM path of the module's policies; the deploy role manages only this path."
  type        = string
  default     = "/"
}
