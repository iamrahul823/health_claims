# The site and the page reader in one image. Nothing private is copied in: see .dockerignore.
FROM python:3.13-slim-trixie

# System libraries that PaddleOCR needs to open images and use several processor cores
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0t64 libgomp1 \
 && rm -rf /var/lib/apt/lists/*

# llama.cpp runs the models for Hindi and difficult handwriting. The models themselves are not in the image: see docker-compose.yml
ADD --checksum=sha256:293962eee48528f6db337469c03056ab02c59c910e8951a18ba9022d304470d5 https://github.com/ggml-org/llama.cpp/releases/download/b13597/llama-b13597-bin-ubuntu-x64.tar.gz /tmp/llama.tar.gz
RUN mkdir /opt/llama && tar -xzf /tmp/llama.tar.gz -C /opt/llama --strip-components=1 && rm /tmp/llama.tar.gz && /opt/llama/llama-server --version

# The site does not run as root
RUN useradd --create-home starr
WORKDIR /app

# Packages first: they are installed again only when these two files change
COPY requirements.txt requirements-reader.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-reader.txt

RUN mkdir data && chown starr:starr data
USER starr

# Download the reading models now (normal and fast), so that the first claim does not wait for them
RUN python -c "from paddleocr import PaddleOCR; [PaddleOCR(text_detection_model_name=f'PP-OCRv6_{size}_det', text_recognition_model_name='PP-OCRv6_medium_rec', use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False, device='cpu', enable_mkldnn=False) for size in ('medium', 'small')]"
ENV PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True PYTHONUNBUFFERED=1

COPY starr ./starr

# One process only: claims are handled in order of arrival
CMD ["python", "-m", "uvicorn", "starr.api:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
