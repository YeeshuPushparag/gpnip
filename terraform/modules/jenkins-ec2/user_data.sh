#!/bin/bash
# First boot: Docker, Java and Jenkins on Amazon Linux 2023.
set -euo pipefail

dnf install -y docker git fontconfig java-21-amazon-corretto-headless
systemctl enable --now docker

curl -fsSL -o /etc/yum.repos.d/jenkins.repo https://pkg.jenkins.io/redhat-stable/jenkins.repo
rpm --import https://pkg.jenkins.io/redhat-stable/jenkins.io-2023.key
dnf install -y jenkins

# Jenkins builds images with the local Docker engine.
usermod -aG docker jenkins

systemctl enable --now jenkins
