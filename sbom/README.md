# SBOM and dependency licenses

Generate CycloneDX inventories locally with:

```bash
cd python
uv export --locked --all-extras --no-dev --preview-features sbom-export --format cyclonedx1.5 --output-file ../sbom/python.cdx.json
cd ../typescript
npm sbom --package-lock-only --sbom-format cyclonedx --omit dev \
  | node --input-type=module -e 'let input=""; for await (const chunk of process.stdin) input += chunk; const bom=JSON.parse(input); bom.metadata.component.name="@aidome/gateway-sdk"; process.stdout.write(JSON.stringify(bom,null,2))' \
  > ../sbom/typescript.cdx.json
cd ../token-helper
uv export --locked --no-dev --preview-features sbom-export --format cyclonedx1.5 --output-file ../sbom/token-helper.cdx.json
```

The `aidome-token` SBOM records the separate token helper's locked runtime graph. The Python SBOM records the locked runtime dependency graph with both optional inference clients, excluding the development dependency group. The Node SBOM uses the package lock and excludes development dependencies. The Python exporter currently omits license declarations, so use package metadata and the internal license review alongside that inventory. Review direct and transitive licenses before any distribution. These inventories do not replace IP/security approval or package namespace review.
