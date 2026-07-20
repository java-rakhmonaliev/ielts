variable "project" {
  description = "Name prefix for resources"
  type        = string
  default     = "ielts"
}

variable "region" {
  description = "AWS region (eu-central-1 = Frankfurt, closest full-service region to Uzbekistan)"
  type        = string
  default     = "eu-central-1"
}

variable "instance_type" {
  description = "EC2 size. t3.micro is free-tier for 12 months; t3.small (2GB) is safer during extraction."
  type        = string
  default     = "t3.small"
}

variable "root_volume_gb" {
  description = "Root disk size in GB (holds the OS, containers, and the Postgres data)"
  type        = number
  default     = 30
}

variable "ssh_public_key" {
  description = "Contents of your SSH public key (e.g. ~/.ssh/id_ed25519.pub) for server access"
  type        = string
}

variable "ssh_ingress_cidr" {
  description = "CIDR allowed to SSH in. Set to YOUR_IP/32 for safety; defaults to anywhere (key-only)."
  type        = string
  default     = "0.0.0.0/0"
}

variable "media_bucket_name" {
  description = "Globally-unique S3 bucket name for media (audio, PDFs, images)"
  type        = string
}
