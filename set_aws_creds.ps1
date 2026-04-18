# ============================================
# AWS Temporary Credentials Setup Script
# Run this script every time your credentials expire
# Usage: Right-click > "Run with PowerShell"
#        OR in PowerShell: . .\set_aws_creds.ps1
# ============================================

# --- PASTE YOUR NEW CREDENTIALS BELOW ---

$env:AWS_ACCESS_KEY_ID     = "PASTE_ACCESS_KEY_HERE"
$env:AWS_SECRET_ACCESS_KEY = "PASTE_SECRET_KEY_HERE"
$env:AWS_SESSION_TOKEN     = "PASTE_SESSION_TOKEN_HERE"
$env:AWS_REGION            = "us-east-1"

# ----------------------------------------

Write-Host "AWS credentials set successfully!" -ForegroundColor Green
Write-Host "Key ID: $($env:AWS_ACCESS_KEY_ID)" -ForegroundColor Cyan
Write-Host "Region: $($env:AWS_REGION)" -ForegroundColor Cyan
Write-Host ""
Write-Host "You can now run the converter in this same PowerShell window." -ForegroundColor Yellow
