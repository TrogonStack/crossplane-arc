# Runtime reasons can contain arbitrary text. Keep only known reason codes.
def reason:
  .reason as $r
  | if (["Completed", "ContainerCannotRun", "ContainerStatusUnknown", "DeadlineExceeded",
         "Error", "Evicted", "NodeLost", "OOMKilled", "Preempted", "Shutdown", "StartError"]
        | index($r)) != null then $r else null end;

def termination:
  if . then {reason: reason, exitCode, signal, finishedAt} else null end;

def containers:
  map(select(.name == "runner" or .name == "dind" or .name == "init-dind-externals")
      | {name, restartCount, terminated: (.state.terminated | termination),
         lastTerminated: (.lastState.terminated | termination)});

if .type == "BOOKMARK" then empty
elif .type == "ERROR" then "Pod watch failed\n" | halt_error(1)
elif (.type == "ADDED" or .type == "MODIFIED" or .type == "DELETED") and .object.kind == "Pod" then
  .type as $event
  | .object
  | {
      observedAt: (now | todateiso8601), event: $event,
      namespace: .metadata.namespace, pool: .metadata.labels["actions.github.com/scale-set-name"],
      pod: .metadata.name, node: .spec.nodeName, deletionTimestamp: .metadata.deletionTimestamp,
      phase: .status.phase, reason: (.status | reason),
      containers: ((.status.containerStatuses // []) | containers),
      initContainers: ((.status.initContainerStatuses // []) | containers)
    }
else "Expected a Pod watch event\n" | halt_error(1)
end
