# Changelog

## [0.12.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.11.0...crossplane-arc@v0.12.0) (2026-12-30)


### ⚠ BREAKING CHANGES

* in unprivileged mode, "docker run --privileged" and Buildx docker-container builders need a runc script in the pool's Docker image. The runner pool reference has the script.

### Features

* run Docker pools without any privileged container ([8890e0f](https://github.com/TrogonStack/crossplane-arc/commit/8890e0f47b57da23bca4f5154b320cf610a56cc6))


### Bug Fixes

* start the Docker image's own entrypoint in both modes ([ccc0abc](https://github.com/TrogonStack/crossplane-arc/commit/ccc0abc1339dbdfb564dc4950987d31186d51141))

## [0.11.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.10.1...crossplane-arc@v0.11.0) (2026-12-29)


### ⚠ BREAKING CHANGES

* new Docker pools need nodes with the arc-docker runtime. Existing Docker pools keep running, but take no change until docker.mode is set.

### Features

* keep Karpenter from ending running jobs by default ([a6a9d5e](https://github.com/TrogonStack/crossplane-arc/commit/a6a9d5e82502848c140e7e27711bb49f84e99c47))
* let a trusted Docker pool pull through a mirror in its cluster ([b68f246](https://github.com/TrogonStack/crossplane-arc/commit/b68f24604082f185826bad5e92c330e553c21443))
* let every runner pool use a shared Actions cache ([b3b25af](https://github.com/TrogonStack/crossplane-arc/commit/b3b25afe06ea19b3efbb581f10fa6aa389eb4751))
* let one runner pool try a setting before all pools get it ([68f5c63](https://github.com/TrogonStack/crossplane-arc/commit/68f5c633be4f4fec0523b7c82c461caff072c698))
* let runner pools use in-cluster services and change one shared setting ([efa3c29](https://github.com/TrogonStack/crossplane-arc/commit/efa3c29e2666647918a426b29b935b9d8f75a437))
* let runners download Actions caches straight from S3 ([916d9c9](https://github.com/TrogonStack/crossplane-arc/commit/916d9c9a567ce19f8c6e2f4ff967afe2b137e46f))
* let runners download Actions caches straight from S3 ([21cd0cb](https://github.com/TrogonStack/crossplane-arc/commit/21cd0cb318209ca1e6b3751d1a308341cae532e8))
* run Docker pools without privileges on the node ([e853721](https://github.com/TrogonStack/crossplane-arc/commit/e853721cfd9ba10ffb23693bae702fc158547825))
* show how long jobs wait for a runner to start ([5f284ff](https://github.com/TrogonStack/crossplane-arc/commit/5f284ff8dfe3c7324d89fe75b8421fe80942a890))
* show how long jobs wait for a runner to start ([608aa63](https://github.com/TrogonStack/crossplane-arc/commit/608aa6355f8babf5d3a4b2d776ca6319146dcec7))
* update service images for security fixes and protect running jobs ([5c27252](https://github.com/TrogonStack/crossplane-arc/commit/5c2725231ba3e40e600987a7fe909f505ef3208d))


### Bug Fixes

* update the cache and build images for security fixes ([4cbde98](https://github.com/TrogonStack/crossplane-arc/commit/4cbde98bd92c6702860007233126e128f0736a18))

## [0.10.1](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.10.0...crossplane-arc@v0.10.1) (2026-12-28)


### Bug Fixes

* let a runner pool use the Actions cache inside its cluster ([666074e](https://github.com/TrogonStack/crossplane-arc/commit/666074e6a951e3d323b79d74ca1155448b34d2ac))
* let a runner pool use the Actions cache inside its cluster ([f86fd89](https://github.com/TrogonStack/crossplane-arc/commit/f86fd89d18ac5949c479280789ed52c6ac7e2b12))

## [0.10.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.9.0...crossplane-arc@v0.10.0) (2026-12-24)


### Features

* let a runner pool's listener tolerate node taints ([#41](https://github.com/TrogonStack/crossplane-arc/issues/41)) ([1dacbaa](https://github.com/TrogonStack/crossplane-arc/commit/1dacbaa59b739f9795fc0660292bd12fe96bfea7))

## [0.9.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.8.0...crossplane-arc@v0.9.0) (2026-12-19)


### Features

* let a pool group binding choose its own dedicated workers ([#40](https://github.com/TrogonStack/crossplane-arc/issues/40)) ([9c2d75b](https://github.com/TrogonStack/crossplane-arc/commit/9c2d75b6028ac28b11158637d312ad2e794f4cf6))
* let runner pools require a Karpenter capacity type ([#38](https://github.com/TrogonStack/crossplane-arc/issues/38)) ([4d00415](https://github.com/TrogonStack/crossplane-arc/commit/4d004152b284f2d10fd5006825d1aab457a560ea))
* verify distinct runner pod completions from captured watch events ([#37](https://github.com/TrogonStack/crossplane-arc/issues/37)) ([c9e6130](https://github.com/TrogonStack/crossplane-arc/commit/c9e61304881a2384b9a73a033ea52e99b414e0a5))

## [0.8.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.7.0...crossplane-arc@v0.8.0) (2026-12-17)


### Features

* **installation:** simplify restricted controller pods and CA trust ([#27](https://github.com/TrogonStack/crossplane-arc/issues/27)) ([7ad50b2](https://github.com/TrogonStack/crossplane-arc/commit/7ad50b26112b9ef72c6394b191af4590fca553c8))
* report pod identity and resource settings in the runner watch ([#31](https://github.com/TrogonStack/crossplane-arc/issues/31)) ([f067da9](https://github.com/TrogonStack/crossplane-arc/commit/f067da9a40f3be237e59b89b3fbdf8a4c889853f))
* verify dedicated runner group access before registration ([#33](https://github.com/TrogonStack/crossplane-arc/issues/33)) ([d5e97f1](https://github.com/TrogonStack/crossplane-arc/commit/d5e97f1cf6290ca0f4dcd1f33d8f8b3e091de2ff))
* verify installed ARC revisions against the package lock ([#29](https://github.com/TrogonStack/crossplane-arc/issues/29)) ([2249418](https://github.com/TrogonStack/crossplane-arc/commit/2249418de09c2d29e4170abe879b35e93db221ee))


### Bug Fixes

* reject stale ARC package health conditions ([#30](https://github.com/TrogonStack/crossplane-arc/issues/30)) ([51dd810](https://github.com/TrogonStack/crossplane-arc/commit/51dd810f5f9fa5ea50aea9f6c81869b04bfd1d64))
* wait for current installation health before registering a runner pool ([#32](https://github.com/TrogonStack/crossplane-arc/issues/32)) ([d2df8d3](https://github.com/TrogonStack/crossplane-arc/commit/d2df8d3ab339f79b21bcbaa6ac0a73be3654b662))

## [0.7.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.6.0...crossplane-arc@v0.7.0) (2026-12-16)


### Features

* support ephemeral tool storage for runner pools ([#23](https://github.com/TrogonStack/crossplane-arc/issues/23)) ([d63d028](https://github.com/TrogonStack/crossplane-arc/commit/d63d0281e08b49939b2469b9c225d18add5b1bc4))

## [0.6.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.5.0...crossplane-arc@v0.6.0) (2026-12-16)


### Features

* bind individual runner pools to approved GitHub groups ([#21](https://github.com/TrogonStack/crossplane-arc/issues/21)) ([d3fbde6](https://github.com/TrogonStack/crossplane-arc/commit/d3fbde6c7a2a2e6da05261a90af58a904c45c6ce))

## [0.5.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.4.0...crossplane-arc@v0.5.0) (2026-12-16)


### Features

* let runner pools opt into Karpenter disruption protection ([#19](https://github.com/TrogonStack/crossplane-arc/issues/19)) ([f35dd7d](https://github.com/TrogonStack/crossplane-arc/commit/f35dd7dfe73cdfe8e8f72f26b356bf677427d7ff))

## [0.4.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.3.1...crossplane-arc@v0.4.0) (2026-12-16)


### Features

* expose runner CPU limits to trusted Docker jobs ([#17](https://github.com/TrogonStack/crossplane-arc/issues/17)) ([e9081fb](https://github.com/TrogonStack/crossplane-arc/commit/e9081fb0535a957fd9a885f819110e90e55b8960))

## [0.3.1](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.3.0...crossplane-arc@v0.3.1) (2026-12-16)


### Bug Fixes

* escape the reserved namespace field in installation CEL rules ([#15](https://github.com/TrogonStack/crossplane-arc/issues/15)) ([cb60fd4](https://github.com/TrogonStack/crossplane-arc/commit/cb60fd4388a88c58c740112ca4877ff111871fbf))

## [0.3.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.2.0...crossplane-arc@v0.3.0) (2026-12-16)


### Features

* share installation settings across independent ARC runner pools ([#13](https://github.com/TrogonStack/crossplane-arc/issues/13)) ([d3de31b](https://github.com/TrogonStack/crossplane-arc/commit/d3de31bb28e6430490c60e98a6a430a77725ccdd))

## [0.2.0](https://github.com/TrogonStack/crossplane-arc/compare/crossplane-arc@v0.1.0...crossplane-arc@v0.2.0) (2026-12-15)


### Features

* default new runner pools to restricted execution ([#11](https://github.com/TrogonStack/crossplane-arc/issues/11)) ([02232a7](https://github.com/TrogonStack/crossplane-arc/commit/02232a7e2249f9b5096d2ca9eb20a85aade8cdd4))

## 0.1.0 (2026-12-15)


### Features

* enable portable ARC runner deployments ([#2](https://github.com/TrogonStack/crossplane-arc/issues/2)) ([a3d3f05](https://github.com/TrogonStack/crossplane-arc/commit/a3d3f059b5ae200b640433595d555dcc0d2c8298))
* install ARC packages together and reuse shared dependencies ([#5](https://github.com/TrogonStack/crossplane-arc/issues/5)) ([0851d8d](https://github.com/TrogonStack/crossplane-arc/commit/0851d8d0d40e5368ab8116b06410c69c5c1547c0))
* publish public ARC packages to GHCR and Upbound ([#9](https://github.com/TrogonStack/crossplane-arc/issues/9)) ([66da36f](https://github.com/TrogonStack/crossplane-arc/commit/66da36f0caf5bcb3a299b4f872114421dae9e725))
* publish the ARC configuration bundle to private GHCR on release ([#7](https://github.com/TrogonStack/crossplane-arc/issues/7)) ([c5effa7](https://github.com/TrogonStack/crossplane-arc/commit/c5effa7ca6174a8dbcca4a7fd654db1453fc6146))
* support ARC on existing clusters with optional EKS capacity ([#3](https://github.com/TrogonStack/crossplane-arc/issues/3)) ([dffa9d5](https://github.com/TrogonStack/crossplane-arc/commit/dffa9d529471a9376ab2eab2de3c4688153f2734))
* support shared and dedicated ARC installations ([#4](https://github.com/TrogonStack/crossplane-arc/issues/4)) ([9841035](https://github.com/TrogonStack/crossplane-arc/commit/9841035aad5899cb8a4c46294c833f06af3d00f4))


### Bug Fixes

* identify the copyright holder ([#1](https://github.com/TrogonStack/crossplane-arc/issues/1)) ([5f26bba](https://github.com/TrogonStack/crossplane-arc/commit/5f26bba9223f9e086a30475f2d589bbd6d9a5465))
* make Upbound publishing opt-in ([#10](https://github.com/TrogonStack/crossplane-arc/issues/10)) ([0f25e99](https://github.com/TrogonStack/crossplane-arc/commit/0f25e99121b8f9d4a922e8dbaef1872fadb2309f))
