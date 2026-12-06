# syntax=docker/dockerfile:1

# Alpine is chosen for its small footprint
# compared to Ubuntu

FROM python:slim-bookworm

# install packages
RUN apt-get update \
    && apt-get install -y \
        gcc \
        g++ \
        libglib2.0-0 \
        python3-dev \
    && pip3 install tenacity requests orjson PyQt5 \
    && apt-get remove -y gcc g++ python3-dev \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# copy over files
WORKDIR /app
RUN mkdir /app/AzerothAuctionAssassinData/
RUN mkdir /app/utils/
COPY ./mega_alerts.py /app/
COPY ./utils/* /app/utils/
COPY ./AzerothAuctionAssassinData/* /app/AzerothAuctionAssassinData/
COPY ./run /app/
RUN chmod +x /app/*

# 48 scan threads otherwise get a glibc arena each, and those never shrink:
# ~950 MB held between scans instead of ~200 MB
ENV MALLOC_ARENA_MAX=2

# make default files
RUN printf "{}" > /app/AzerothAuctionAssassinData/desired_ilvl.json
RUN printf "[]" > /app/AzerothAuctionAssassinData/desired_ilvl_list.json
RUN printf "{}" > /app/AzerothAuctionAssassinData/desired_items.json
RUN printf "{}" > /app/AzerothAuctionAssassinData/desired_pets.json
RUN printf "{}" > /app/AzerothAuctionAssassinData/mega_data.json

CMD ["python3", "/app/mega_alerts.py"]