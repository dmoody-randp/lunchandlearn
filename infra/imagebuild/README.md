# infra/imagebuild — Docker-less harness image build

A CodeBuild project (`llm-arena-harness-build`) builds `harness/` and pushes `llm-arena-harness:<image_tag>` (default `latest`) to ECR, so
no local Docker daemon is needed. `scripts/build_image.sh` zips the git-tracked harness files (exclusion list shared with
`deploy.sh`'s `src-<hash>`, see `scripts/harness_src.sh`), uploads the zip to the source bucket `llm-arena-imagebuild-<acct>` (key
`harness-src.zip`), starts the build, and polls it (bounded by `BUILD_MAX_WAIT_S`, default 1800 s; the project itself times out after 30 min).
The tag is fixed in the project definition, so `IMAGE_TAG` other than `latest` is rejected in CodeBuild mode (use `BUILD_MODE=docker`).

The base image is `var.base_image` (default: the ECR Public mirror of `python:3.12-slim`, to avoid Docker Hub pull limits).

## Accepted demo risks

* **Privileged build + writable source bucket = image influence.** The project runs with `privileged_mode = true` (needed for
  `docker build`), and anyone with `s3:PutObject` on the source bucket can change what gets built and pushed as the harness image, which later
  runs with the contestant task role. Mitigation: the bucket is deployer-only by IAM (public access blocked, no bucket policy for anyone else).
* **Base image by mutable tag.** `var.base_image` is a tag, not a digest; a rebuild may pull a different base. Future work: pin the digest.
* **Mutable ECR tag `latest`** is what Fargate runs; the `src-<hash>` tag on the same digest only records which source built it.
* **The rubric is readable by contestants** (the image's contestant role can `GetItem` the full task item); see the root README's accepted-risk list.
