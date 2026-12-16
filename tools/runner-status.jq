# Runtime reasons can contain arbitrary text. Keep only known reason codes.
def reason:
  .reason as $r
  | if (["Completed", "ContainerCannotRun", "ContainerStatusUnknown", "DeadlineExceeded",
         "Error", "Evicted", "NodeLost", "OOMKilled", "Preempted", "Shutdown", "StartError"]
        | index($r)) != null then $r else null end;

def termination:
  if . then {reason: reason, exitCode, signal, finishedAt} else null end;

def runner_container:
  select(.name == "runner" or .name == "dind" or .name == "init-dind-externals");

def containers:
  map(runner_container
      | {name, restartCount, terminated: (.state.terminated | termination),
         lastTerminated: (.lastState.terminated | termination)});

def quantities:
  (. // {})
  | with_entries(select(.key == "cpu" or .key == "memory" or .key == "ephemeral-storage"));

def resources:
  [(.containers[]?, .initContainers[]?)
   | runner_container
   | {key: .name, value: {
        requests: (.resources.requests | quantities),
        limits: (.resources.limits | quantities)
      }}]
  | from_entries;

def tool_storage_limit:
  [(.containers[]?, .initContainers[]?, .ephemeralContainers[]?)
   | .volumeMounts[]? | select(.name == "arc-tools")] as $mounts |
  if any(.containers[]? | select(.name == "runner") | .volumeMounts[]?;
         .name == "arc-tools" and .mountPath == "/home/runner/arc-tools" and (.readOnly | not))
     and ($mounts | length) == 1 then
    first(.volumes[]? | select(.name == "arc-tools" and (.emptyDir.medium // "") == "")
          | .emptyDir.sizeLimit) // null
  else null end;

if .type == "BOOKMARK" then empty
elif .type == "ERROR" then "Pod watch failed\n" | halt_error(1)
elif (.type == "ADDED" or .type == "MODIFIED" or .type == "DELETED") and .object.kind == "Pod" then
  .type as $event
  | .object
  | {
      observedAt: (now | todateiso8601), event: $event,
      namespace: .metadata.namespace, pool: .metadata.labels["actions.github.com/scale-set-name"],
      pod: .metadata.name, uid: .metadata.uid, node: .spec.nodeName, deletionTimestamp: .metadata.deletionTimestamp,
      unschedulable: any(.status.conditions[]?;
        .type == "PodScheduled" and .status == "False" and .reason == "Unschedulable"),
      resources: (.spec | resources), toolStorageLimit: (.spec | tool_storage_limit),
      phase: .status.phase, reason: (.status | reason),
      containers: ((.status.containerStatuses // []) | containers),
      initContainers: ((.status.initContainerStatuses // []) | containers)
    }
else "Expected a Pod watch event\n" | halt_error(1)
end
