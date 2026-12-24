#!/usr/bin/env bash
# Build the generator image, or push it to ECR.
#   bash ci/image.sh tag     print the image tag
#   bash ci/image.sh build   build, then run a small simulation inside it
#                            (skipped if ECR already has the tag)
#   bash ci/image.sh push    log in to ECR and push (skipped if the tag exists)
#
# The tag is a short hash of the files that go into the image, so it changes only
# when the image would change. A commit that touches only a README, the tests or
# these scripts gives the same tag, and the push is skipped because ECR already
# has it. ECR tags are immutable, so a tag is never replaced.
set -euo pipefail
cd "$(dirname "$0")/.."

REGION="${AWS_DEFAULT_REGION:-ap-south-1}"
REPO="${ECR_REPOSITORY:-gpnip-generator}"
COMMIT="$(git rev-parse --short=12 HEAD)"

# Everything the Dockerfile copies, plus the Dockerfile itself. ls-tree lists
# each file's content hash, so editing a file changes the tag.
TAG="src-$(git ls-tree -r HEAD -- Dockerfile .dockerignore \
    requirements/generator.txt simulation producers schemas | git hash-object --stdin | cut -c1-12)"

account() {
    aws sts get-caller-identity --query Account --output text
}

# True when ECR already holds this tag, which means this exact image exists.
tag_in_ecr() {
    aws ecr describe-images --repository-name "$REPO" \
        --image-ids imageTag="$TAG" >/dev/null 2>&1
}

case "${1:-}" in
tag)
    echo "$TAG"
    ;;
build)
    # Nothing that goes into the image changed, so there is nothing to build.
    # If ECR cannot be asked (no AWS access, for example), build anyway.
    if tag_in_ecr; then
        echo "${REPO}:${TAG} is already in ECR; image unchanged, skipping the build."
        exit 0
    fi

    # The label records which commit first produced this image.
    docker build --label "git.commit=${COMMIT}" -t "${REPO}:${TAG}" .

    # Prove the image works: produce a small dataset, schema-checked, inside it.
    docker run --rm "${REPO}:${TAG}" simulation.run \
        --transactions 200 --schema-check sample --out /data

    # And that the Kafka programs and their libraries load (no cluster needed).
    docker run --rm "${REPO}:${TAG}" producers.publish --help >/dev/null
    docker run --rm "${REPO}:${TAG}" producers.check --help >/dev/null
    ;;
push)
    REGISTRY="$(account).dkr.ecr.${REGION}.amazonaws.com"
    IMAGE="${REGISTRY}/${REPO}:${TAG}"

    if tag_in_ecr; then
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
    echo "usage: bash ci/image.sh tag|build|push" >&2
    exit 2
    ;;
esac
