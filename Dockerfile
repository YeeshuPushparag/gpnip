# Generator image: runs the simulator, the S3 uploader and the Kafka producer.
#   docker build -t gpnip-generator .
#   docker run --rm -v "${PWD}/data:/data" gpnip-generator simulation.run --transactions 5000 --out /data
#   docker run --rm gpnip-generator simulation.upload --bucket <bucket> --out /data
# The entrypoint is `python -m`, so the first argument is the module to run.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY requirements/generator.txt requirements/generator.txt
RUN pip install -r requirements/generator.txt

COPY simulation/ simulation/
COPY producers/ producers/
COPY schemas/ schemas/

# Run as an ordinary user; no credentials are baked into the image.
RUN useradd --create-home --uid 10001 gpnip \
    && mkdir /data \
    && chown gpnip /data
USER gpnip

VOLUME /data

ENTRYPOINT ["python", "-m"]
CMD ["simulation.run", "--help"]
