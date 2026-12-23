#!/usr/bin/env bash
# Build the generator image, or push it to ECR.
#   bash ci/image.sh build   build, then run a small simulation inside it
#   bash ci/image.sh push    log in to ECR and push (skipped if the tag exists)
# The tag is the git commit. ECR tags are immutable, so a tag is never replaced.
set -euo pipefail
cd "$(dirname "$0")/.."

REGION="${AWS_DEFAULT_REGION:-ap-south-1}"
REPO="${ECR_REPOSITORY:-gpnip-generator}"
TAG="$(git rev-parse --short=12 HEAD)"

account() {
    aws sts get-caller-identity --query Account --output text
}

case "${1:-}" in
build)
    docker build -t "${REPO}:${TAG}" .

    # Prove the image works: produce a small dataset, schema-checked, inside it.
    docker run --rm "${REPO}:${TAG}" simulation.run \
        --transactions 200 --schema-check sample --out /data
    ;;
push)
    REGISTRY="$(account).dkr.ecr.${REGION}.amazonaws.com"
    IMAGE="${REGISTRY}/${REPO}:${TAG}"

    if aws ecr describe-images --repository-name "$REPO" \
        --image-ids imageTag="$TAG" >/dev/null 2>&1; then
        echo "${REPO}:${TAG} is already in ECR; nothing to push."
        exit 0
    fi

    # Keep the registry login out of the Jenkins user's home folder.
    DOCKER_CONFIG="$(mktemp -d)"
    export DOCKER_CONFIG
    trap 'rm -rf "$DOCKER_CONFIG"' EXIT

    aws ecr get-login-password --region "$REGION" |
        docker login --username AWS --password-stdin "$REGISTRY"

    docker tag "${REPO}:${TAG}" "$IMAGE"
    docker push "$IMAGE"
    echo "Pushed $IMAGE"
    ;;
*)
    echo "usage: bash ci/image.sh build|push" >&2
    exit 2
    ;;
esac
