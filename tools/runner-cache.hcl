variable "ARC_BUILDKIT_CACHE_REPOSITORY" {
  default = ""
  validation {
    condition = can(regex("^[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+){3,}$", ARC_BUILDKIT_CACHE_REPOSITORY))
    error_message = "Set cache.buildkit.repositoryPrefix on the runner pool."
  }
}

variable "GITHUB_REPOSITORY_ID" {
  default = ""
  validation {
    condition = can(regex("^[0-9]{1,20}$", GITHUB_REPOSITORY_ID))
    error_message = "Run this target in a GitHub Actions job with a repository ID."
  }
}

variable "ARC_CACHE_SCOPE" {
  default = "default"
  validation {
    condition = can(regex("^[a-z0-9-]{1,64}$", ARC_CACHE_SCOPE))
    error_message = "Use a short lowercase image or platform name as the cache scope."
  }
}

cache_ref = "${ARC_BUILDKIT_CACHE_REPOSITORY}:${GITHUB_REPOSITORY_ID}-${ARC_CACHE_SCOPE}"

target "default" {
  cache-from = ["type=registry,ref=${cache_ref}"]
  cache-to   = ["type=registry,ref=${cache_ref},mode=max"]
}
