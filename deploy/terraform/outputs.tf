output "public_ip" {
  description = "The server's Elastic IP — put this in DJANGO_ALLOWED_HOSTS / CSRF_TRUSTED_ORIGINS / SITE_URL and GHA's DEPLOY_HOST"
  value       = aws_eip.web.public_ip
}

output "media_bucket" {
  description = "S3 bucket for media — put this in AWS_STORAGE_BUCKET_NAME"
  value       = aws_s3_bucket.media.bucket
}

output "ssh_command" {
  value = "ssh ubuntu@${aws_eip.web.public_ip}"
}
