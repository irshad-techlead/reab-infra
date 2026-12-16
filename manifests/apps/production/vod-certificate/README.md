# REAB production video certificates

The production Issuer uses the reab-production-vod-acme IAM role. Its trust and inline vod-certificate-dns01 policy are recorded in trust.json and dns.json. Only the two ACME validation TXT records can be changed. Issuance and key rotation are managed by cert-manager.

The daily job runs at 02:37 UTC. It imports the dedicated chain and key directly into BytePlus Certificate Center when the fingerprint changes. The state ConfigMap stores the certificate ID, fingerprint and expiry only. The job checks both public TLS fingerprints after binding. It refuses to replace a newer certificate. Keep the pinned backend image available because it supplies the existing BytePlus signer.

To investigate, check the vod-playback Certificate, the latest vod-certificate-sync Job and the public certificates with SNI. Preserve vod-certificate-state across deployments. If the state is lost, compare the existing BytePlus certificate ID, public fingerprints and issued leaf before restoring the state. Never print the TLS Secret or the BytePlus credential values.
