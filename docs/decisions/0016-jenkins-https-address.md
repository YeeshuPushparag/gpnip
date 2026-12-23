# ADR 0016 — HTTPS address for Jenkins

Status: accepted (supersedes the port-forwarding access for the web page in ADR 0015)

## Context

GitHub must reach Jenkins to start pipelines on a push, which port forwarding
from a laptop cannot do. The same pattern (ALB, certificate, Route53) is already
used in the risk-engine project.

## Decision

1. **`modules/jenkins-alb`**: an internet-facing Application Load Balancer in the
   two public subnets, HTTPS on 443 (TLS 1.3 policy), HTTP redirected to HTTPS,
   forwarding to Jenkins on 8080 with a health check on `/login`.
2. **Certificate in this region.** A load balancer can only use certificates from
   its own region; the existing `pushparag.online` certificate is in us-east-1, so
   a new free one is requested for `gpnip-jenkins.pushparag.online` and validated
   with DNS records in the existing hosted zone (which is only read, not owned).
3. **Jenkins' door 8080 is open to the load balancer's security group only.** The
   shell is still Session Manager; there is no SSH and no port 22.
4. **Open to the internet by default** (`jenkins_allowed_cidrs`) so GitHub
   webhooks work; Jenkins' own login protects it. It can be narrowed.
5. The Terraform role gains Route53 (read the zone, change records), ACM and
   Elastic Load Balancing actions.

## Consequences

- About $20 a month more while it exists. `terraform destroy` removes the
  load balancer, certificate and record; the hosted zone is untouched.
- The domain's other records (risk-engine) are not modified; only the
  `gpnip-jenkins` record and the certificate validation records are added.
- Written without being applied in the authoring environment; the first
  `terraform plan` is the first check.
