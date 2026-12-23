variable "repositories" {
  description = "Repository names. Keep the gpnip- prefix: the Terraform role may only manage gpnip-* repositories."
  type        = list(string)
}

variable "keep_images" {
  description = "Images kept per repository; older ones expire."
  type        = number
  default     = 10
}
