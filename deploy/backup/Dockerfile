# Debian-based postgres image: ships pg_dump and GnuPG, so nothing is downloaded at build time
# except s3cmd itself (needed for the offsite upload -- see backup.sh's upload()).
FROM postgres:16
RUN apt-get update && apt-get install -y --no-install-recommends s3cmd ca-certificates && rm -rf /var/lib/apt/lists/*
COPY backup.sh /usr/local/bin/erp-backup
RUN chmod 755 /usr/local/bin/erp-backup
ENTRYPOINT ["/usr/local/bin/erp-backup"]
