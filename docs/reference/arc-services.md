# ARC build and cache services

The [arc-services package](../../packages/arc-services/crossplane.yaml) provides independent, namespaced APIs in `arc.trogonstack.github.io/v1alpha1`. Each request creates resources with its name in its namespace. Workload pods carry `app.kubernetes.io/name` equal to that name. Use separate names for workloads that share a namespace.

| API | Resources | Runner connection |
| --- | --- | --- |
| [ARCBuildKit](../../packages/arc-services/examples/buildkit.yaml.tmpl) | Rootless BuildKit DaemonSet and configuration ConfigMap | Unix socket on the runner node |
| [ARCRegistryMirror](../../packages/arc-services/examples/registry-mirror.yaml.tmpl) | Docker Hub pull-through registry, ClusterIP Service and PVC | HTTP, Service port 5000 by default |
| [ARCActionsCache](../../packages/arc-services/examples/actions-cache.yaml.tmpl) | GitHub Actions cache server, ServiceAccount, ClusterIP Service and PVC | HTTP, Service port 80 by default |

## Installation requirements

Build with `crossplane xpkg build --package-root packages/arc-services --ignore 'render/*.yaml,setup/*.yaml' --package-file arc-services.xpkg`. The [ClusterRole](../../packages/arc-services/setup/rbac.yaml) grants the Crossplane RBAC manager the permissions to reconcile these objects. Grant equivalent access when using custom RBAC. Restrict write access to these APIs to trusted operators, particularly for host mounts and service accounts associated with IAM roles.

The target cluster supplies namespaces, storage classes, DNS, network policies and any referenced CA ConfigMaps. Allow the runner pods to reach each selected Service and allow the server pods to reach their upstreams. The mirror listens on TCP 5000 and the Actions cache listens on TCP 3000. Restrict access to each service to its intended CI trust domain.

## Placement and trust

All requests accept `spec.nodeSelector` and `spec.tolerations`. BuildKit adds the label selector and matching `NoSchedule` toleration for `workload=<spec.workload>`, defaulting to `ci`. The other services use normal cluster scheduling so they can remain available while CI workers scale to zero.

Set `spec.caConfigMapName` to mount a complete PEM bundle from the key `ca-certificates.crt` in the same namespace. The containers use their image trust stores when this field is omitted. Rotate the ConfigMap name to trigger a rollout.

## ARCBuildKit

The required `spec.hostPath` points to a dedicated directory under `/mnt` or `/var/lib`. BuildKit stores layers in `state` and serves its socket in `run`. Dedicate one path per daemon on each node. The cache survives pod replacements on that node. Node replacement discards node-local data.

The node must support rootless user namespaces. The pod uses a directory ownership init container, hostPath mounts and unconfined seccomp and AppArmor profiles for BuildKit. Run trusted builds together because they share the daemon. A DaemonSet with no eligible nodes can be Ready before any builder starts.

The pinned RootlessKit image maps its internal group 0 to GID 1000 on the worker. BuildKit uses `--group=0` inside that namespace and opens a socket with mode `0660`. A runner with a different UID needs group 1000 to connect. Mount only the socket directory read-only. Confirm the group with `id -G` and run `buildctl --addr "$BUILDKIT_HOST" debug workers` from the runner after startup and after a builder restart.

The example uses the mirror at `registry-mirror.registry-mirror.svc:5000`. Omit `spec.registryMirror` for direct Docker Hub access. A change to the generated BuildKit configuration rolls the DaemonSet.

For the example, merge these fields into the runner's existing `spec.values.template.spec`. Keep the runner's image, command, placement and other mounts. The runner needs a compatible BuildKit client. A workflow using Buildx selects the remote driver with this socket as its endpoint. On a newly launched node wait for the builder to report workers before the first build.

```yaml
securityContext:
  supplementalGroups: [1000]
containers:
  - name: runner
    env:
      - name: BUILDKIT_HOST
        value: unix:///mnt/buildkit/buildkitd.sock
    volumeMounts:
      - name: buildkit-socket
        mountPath: /mnt/buildkit
        readOnly: true
volumes:
  - name: buildkit-socket
    hostPath:
      path: /var/lib/arc-buildkit/run
      type: DirectoryOrCreate
```

## ARCRegistryMirror and ARCActionsCache

### Claim ownership

The mirror and cache each use one replica and one writable data volume. Select ownership at creation. The claim name, policy and storage class cannot be switched in place. Keep the SQLite index paired with its original S3 bucket.

| Example `spec.storage` | Controller and claim behavior |
| --- | --- |
| `{existingClaim: ci-data}` | A Deployment mounts the named claim in the same namespace. Crossplane leaves creation, resizing and deletion with the current owner. Omit all other storage fields. |
| `{size: 5Gi, retentionPolicy: Retain}` | A StatefulSet creates `data-<request-name>-0` and retains it on scale-down or deletion. The StatefulSet uses a separate headless Service named `<request-name>-pods`. |
| `{size: 5Gi, retentionPolicy: Delete}` | A Deployment uses a composed claim named after the request. Removing the request deletes that claim. This is the default for requests with `size` and no explicit policy. |

For new claims, select a positive whole quantity in Mi, Gi or Ti. Set `storageClassName` or use the cluster default. The storage class reclaim policy determines what happens to the underlying volume when a claim is deleted. **Namespace deletion removes even retained and externally managed claims.** Use an independently managed namespace for data that must survive installation removal.

`Retain` requires [StatefulSet claim retention](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/#persistentvolumeclaim-retention), stable in Kubernetes 1.32. Use a request name of at most 58 characters. The claim template size is immutable. Expand its PVC separately when supported by the storage class. Recreating the same request in the same namespace reuses the retained claim, so check its contents before reusing that name.

Before handing off an existing service, stop the old writer and ensure its reconciler will preserve the claim. Set `existingClaim` on the new request and verify that the new pod can write to the data directory as UID and GID 1000. A missing claim leaves the new pod pending. ReadWriteOnce allows multiple pods on the same node, so it cannot prevent concurrent writers on its own.

### Service connections

`spec.port` selects the Service port. Use the matching address in runner configuration. An `ARCRunnerPool` takes the mirror address in [`docker.mirror`](runner-pool.md#docker-and-registry-trust) with `scheme: HTTP`. For an `ARCRunnerScaleSet`, append these entries to `spec.docker.args` in the [Docker runner example](../../packages/arc/examples/runner-docker.yaml.tmpl).

```yaml
- --registry-mirror=http://registry-mirror.registry-mirror.svc:5000
- --insecure-registry=registry-mirror.registry-mirror.svc:5000
```

For the Actions cache, `spec.bucket` and `spec.region` identify the S3 archive store. Bind the cache service account to an IAM role through EKS Pod Identity before the cache pod starts. The association must match the cache namespace and request name. Grant the role access to the bucket and its encryption key. The PVC holds the SQLite index. `spec.cleanupAfterDays` defaults to 7 and `spec.maxSizeBytes` defaults to 53687091200.

By default the server passes every download through its one pod. Set `spec.directDownloads: true` to let it answer with a presigned S3 URL, so the runner reads the archive from the bucket. The server also merges each upload into one object after the save, because S3 cannot serve separate parts as one file. Until the merge ends, a download still passes through the server. Check these points before you turn it on.

- The runners must reach the bucket's S3 endpoint. A runner that cannot reach it gets no cached files. On AWS, use an S3 gateway endpoint to keep this traffic off a NAT gateway.
- Each URL reads one object and expires after 10 minutes. Anyone who has the URL can use it in that time, so keep it out of public job logs.
- No build may use BuildKit's `type=gha` cache. When a download drops, BuildKit resumes it with a header that S3 ignores, and the build fails on a corrupted layer. The server itself honors the header, so these builds work with direct downloads off.

The runner image must support redirecting the Actions results endpoint. For an image that honors `CUSTOM_ACTIONS_RESULTS_URL`, set it to `http://actions-cache.actions-cache.svc:80/` for the example. Verify a save and restore across separate runner pods. A healthy HTTP probe alone cannot establish bucket access or runner compatibility.
