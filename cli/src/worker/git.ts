import type {
  GitWorkerEventAdd,
  GitWorkerEventClone,
  GitWorkerEventRemoteSetup,
} from "./types/git-context.ts"
import type { GitAnnexAttributes, GitAnnexBackend } from "../gitattributes.ts"
import { matchGitAttributes, parseGitAttributes } from "../gitattributes.ts"
import { dirname, join } from "@std/path"
import { default as git, STAGE, TREE } from "isomorphic-git"
import { logger, setupLogging } from "../logger.ts"
import { PromiseQueue } from "./queue.ts"
import { checkKey, storeKey } from "./transferKey.ts"
import ProgressBar from "@deno-library/progress"
import type { AnnexKeyPaths } from "./annex.ts"
import { annexAdd, getAnnexKeys, hashDirLower, readAnnexPath } from "./annex.ts"
import { GitWorkerContext } from "./types/git-context.ts"
import { resetWorktree } from "./resetWorktree.ts"
import { getDefault } from "./getDefault.ts"
import { transformEol } from "./transformEol.ts"
import { CommitBuilder } from "./commitBuilder.ts"
import { pushBranch } from "./pushBranch.ts"

let context: GitWorkerContext
let attributesCache: GitAnnexAttributes

async function done() {
  logger.info("Git worker shutdown.")
  // @ts-ignore
  await globalThis.postMessage({
    command: "closed",
  })
  await globalThis.close()
}

/**
 * Clone or fetch the draft
 */
async function update(event: GitWorkerEventClone) {
  const version = event.data?.version
  try {
    await context.fs.promises.access(join(context.repoPath, ".git"))
    logger.info(
      `Fetching ${context.datasetId} from "${context.repoEndpoint}"`,
    )
    // Reset first to be sure that an interrupted run didn't create untracked files
    await resetWorktree(context, await getDefault(context))
    logger.info("Fetching all branches.")
    // Now fetch and checkout the default branch
    await git.fetch(context.config())
    logger.info("Merging git-annex branch.")
    // Merge remote git-annex changes
    await git.merge(
      {
        ...context.config(),
        author: context.author,
        ours: "git-annex",
        theirs: "origin/git-annex",
      },
    )
    // Make sure the default branch checkout is updated
    const defaultBranch = await getDefault(context)
    // Merge remote default branch changes
    await git.merge(
      {
        ...context.config(),
        author: context.author,
        ours: defaultBranch,
        theirs: `origin/${defaultBranch}`,
      },
    )
    const ref = version || defaultBranch
    logger.info(`Checking out ${ref} branch.`)
    await git.checkout({
      ...context.config(),
      ref, // Checkout main
      noUpdateHead: false, // Make sure we update the local branch HEAD
    })
  } catch (_err) {
    logger.info(
      `Cloning ${context.datasetId} from "${context.repoEndpoint}"`,
    )
    // Get the default branch
    await git.clone(context.config())
    // Checkout a specific version if needed
    if (version) {
      logger.info(`Checking out ${version}.`)
      await git.checkout({ ...context.config(), ref: version })
    }
    await git.fetch({ ...context.config(), ref: "git-annex" })
    try {
      await git.branch({
        ...context.config(),
        object: "origin/git-annex",
        ref: "git-annex",
      })
    } catch (_err) {
      logger.info(`git-annex branch creation skipped, already present`)
    }
  }
  logger.info(`${context.datasetId} draft fetched!`)
}

/**
 * Stages removal of all files from the working tree
 * Used when the --delete flag prior to adding new files
 */
async function clearWorktree() {
  logger.info(`Clearing working tree (--delete flag)...`)
  await resetWorktree(context, await getDefault(context))
  let fileCount = 0
  for (const file of await git.listFiles({ ...context.config() })) {
    if (file === ".gitattributes" || file === ".datalad/config") {
      continue
    }
    await git.remove({
      ...context.config(),
      filepath: file,
    })
    const filePath = join(context.repoPath, file)
    if ((await context.fs.promises.lstat(filePath)).isSymbolicLink()) {
      await context.fs.promises.unlink(filePath)
    } else {
      await context.fs.promises.rm(filePath)
    }
    fileCount += 1
  }
  logger.info(`Cleared working tree (${fileCount} files removed)`)
}

/**
 * Metadata files OpenNeuro itself writes and reads back as plain YAML/JSON.
 * These must never be annexed, even for datasets created before this rule
 * was added to the default .gitattributes template (see services/datalad's
 * GIT_ATTRIBUTES), whose committed .gitattributes predates and therefore
 * lacks a matching entry.
 */
const ALWAYS_UNANNEXED_PATTERNS = ["datacite.yml", "datacite.yaml"]

/**
 * Load or return a cache copy of .gitattributes
 */
async function getGitAttributes(): Promise<GitAnnexAttributes> {
  if (!attributesCache) {
    const options = context.config()
    try {
      const defaultBranch = await getDefault(context)
      const oid = await git.resolveRef({ ...options, ref: defaultBranch })
      const rawAttributes = await git.readBlob({
        ...options,
        oid,
        filepath: ".gitattributes",
      })
      const stringAttributes = new TextDecoder().decode(rawAttributes.blob)
      attributesCache = parseGitAttributes(stringAttributes)
      // Always apply these overrides last so they win even if the dataset's
      // own .gitattributes has no matching rule (or disagrees with it).
      Object.assign(
        attributesCache,
        parseGitAttributes(
          ALWAYS_UNANNEXED_PATTERNS
            .map((pattern) => `${pattern} annex.largefiles=nothing`)
            .join("\n"),
        ),
      )
    } catch (_err) {
      logger.error(
        "Dataset repository is missing .gitattributes and may be improperly initialized.",
      )
      await done()
    }
  }
  return attributesCache
}

/**
 * Decide if this incoming file is annexed or not
 */
async function shouldBeAnnexed(
  relativePath: string,
  size: number,
): Promise<GitAnnexBackend> {
  const gitAttributes = await getGitAttributes()
  const attributes = matchGitAttributes(gitAttributes, relativePath)
  if (attributes.largefiles) {
    if (size > attributes.largefiles && attributes.backend) {
      return attributes.backend
    } else {
      return "GIT"
    }
  }
  // No rules matched, default to annex
  return "SHA256E"
}

/**
 * git-annex add equivalent
 */
/**
 * How many paths to stage per git.add call.
 *
 * isomorphic-git re-serializes and rewrites the whole index on every add, so
 * adding one path at a time costs O(n) per file and O(n^2) overall. Batching
 * makes the index cost negligible: staging 20k files took 1173s one at a time
 * and 6.1s in batches of 1000.
 *
 * The batch is flushed after every chunk and again at the end, so at most this
 * many files need restaging if the process dies mid-run.
 */
const ADD_BATCH_SIZE = 500

async function add(event: GitWorkerEventAdd) {
  let completed = 0
  let lastRendered = -1
  const totalFiles = event.data.paths.length
  const progress = new ProgressBar({
    title: "Adding files",
    total: totalFiles,
  })
  const renderProgress = async () => {
    if (totalFiles > 0 && completed !== lastRendered) {
      lastRendered = completed
      await progress.render(completed)
    }
  }
  await renderProgress()
  const pending: string[] = []
  const flushPending = async () => {
    if (pending.length === 0) return
    await git.add({
      ...context.config(),
      filepath: pending.length === 1 ? pending[0] : [...pending],
    })
    pending.length = 0
    await renderProgress()
  }

  for (const file of event.data.paths) {
    let size
    try {
      const stats = await context.fs.promises.stat(file.path)
      size = stats.size
    } catch (err) {
      // Log the underlying error - it is not always a filesystem problem and
      // discarding it makes unrelated failures look like broken symlinks.
      logger.error(
        `Failed to stat "${file.path}": ${
          err instanceof Error ? (err.stack ?? err.message) : String(err)
        }`,
      )
      console.log(
        `${file.relativePath} could not be added, check if this file is accessible and not a broken symlink.`,
      )
      completed += 1
      continue
    }
    const annexed = await shouldBeAnnexed(file.relativePath, size)
    if (annexed === "GIT") {
      // Simple add case
      const targetPath = join(context.repoPath, file.relativePath)
      // Verify parent directories exist
      await context.fs.promises.mkdir(dirname(targetPath), { recursive: true })
      // Apply .gitattributes eol filter
      const gitAttributes = await getGitAttributes()
      const attributes = matchGitAttributes(gitAttributes, file.relativePath)
      if (attributes.text === "auto" || attributes.eol) {
        logger.info(`EOL\t${file.relativePath}`)
        const fileHandle = await context.fs.promises.open(file.path, "r")
        const targetHandle = await context.fs.promises.open(targetPath, "w")
        await transformEol(fileHandle, targetHandle)
      } else {
        // Copy all other non-annexed files for git index creation
        await context.fs.promises.copyFile(file.path, targetPath)
      }
      pending.push(file.relativePath)
      logger.info(`Add\t${file.relativePath}`)
    } else {
      if (
        await annexAdd(annexed, file.path, file.relativePath, size, context)
      ) {
        pending.push(file.relativePath)
        logger.info(`Annexed\t${file.relativePath}`)
      } else {
        logger.info(`Unchanged\t${file.relativePath}`)
      }
    }
    completed += 1
    if (pending.length >= ADD_BATCH_SIZE) {
      await flushPending()
    } else if (completed % ADD_BATCH_SIZE === 0) {
      await renderProgress()
    }
  }
  await flushPending()
  await renderProgress()
}

/**
 * Generate a commit for remote.log updates if needed
 */
async function remoteSetup(event: GitWorkerEventRemoteSetup) {
  await commitAnnexBranch(event.data?.version)
}

/**
 * Generate one commit for all pending git-annex branch changes
 */
async function commitAnnexBranch(version?: string) {
  // Find the UUID of this repository if it exists already
  const expectedRemote = "OpenNeuro" // TODO - This could be more flexible?
  let uuid
  let uuidLog = ""
  try {
    uuidLog = await readAnnexPath("uuid.log", context)
    for (const line of uuidLog.split(/\n/)) {
      if (line.includes(expectedRemote)) {
        const endUuid = line.indexOf(" ")
        uuid = line.slice(0, endUuid)
      }
    }
  } catch (err) {
    if (err instanceof Error && err.name !== "NotFoundError") {
      throw err
    }
  }

  // If no UUID was found for this repo, generate one and add it to the remote.log
  if (!uuid) {
    uuid = crypto.randomUUID()
    logger.info(`Generated new UUID for this repository: ${uuid}`)
  }

  // Begin building commit for git-annex branch updates
  const builder = new CommitBuilder(context)
  let changes = false
  // Add a remote.log entry if one does not exist
  let remoteLog = ""
  const newRemoteLog =
    `${uuid} autoenable=true name=openneuro type=external externaltype=openneuro encryption=none url=${context.repoEndpoint}\n`
  try {
    remoteLog = await readAnnexPath("remote.log", context)
  } catch (_err) {
    // Continue if the error is remote.log is not found
  }
  // Add this remote if it's not already in remote.log
  if (!remoteLog.includes(uuid)) {
    builder.add("remote.log", newRemoteLog + remoteLog)
    changes = true
  }
  // Add logs for each annexed file
  const annexKeys = await getAnnexKeys("HEAD", logger, context)
  for (const [key, _path] of Object.entries(annexKeys)) {
    const hashDir = join(...await hashDirLower(key))
    const annexBranchPath = join(hashDir, `${key}.log`)
    let log
    try {
      log = await readAnnexPath(annexBranchPath, context)
    } catch (err) {
      if (err instanceof Error && err.name === "NotFoundError") {
        logger.debug(`Annex branch object "${annexBranchPath}" not found`)
      } else {
        throw err
      }
    }
    if (log && log.includes(uuid)) {
      continue
    } else {
      const timestamp = (performance.timeOrigin + performance.now()) /
        1000.0
      const newAnnexLog = `${timestamp}s 1 ${uuid}\n${log ? log : ""}`
      builder.add(annexBranchPath, newAnnexLog)
      changes = true
    }
  }
  // Skip commit if no changes are needed for either remote.log or new annexed objects
  if (changes) {
    // Show a better commit message for when only the remote is updated
    if (Object.keys(annexKeys).length === 0) {
      await builder.commit("git-annex", "[OpenNeuro CLI] Configured remote")
    } else {
      await builder.commit(
        "git-annex",
        "[OpenNeuro CLI] Added annexed objects",
      )
    }
  }
}

/**
 * `git commit` equivalent
 */
async function commit() {
  const options = context.config()
  let generateCommit = false
  let changes = 0
  const tree = await git.walk({
    ...options,
    trees: [TREE({ ref: "HEAD" }), STAGE()],
    map: async function (filepath, [A, B]) {
      if (await A?.type() === "blob" || await B?.type() === "blob") {
        const Aoid = await A?.oid()
        const Boid = await B?.oid()
        let type = "equal"
        if (Aoid !== Boid && Aoid !== undefined && Boid !== undefined) {
          logger.info(`modified:\t${filepath}`)
          type = "modify"
        }
        if (Aoid === undefined) {
          logger.info(`new file:\t${filepath}`)
          type = "add"
        }
        if (Boid === undefined) {
          logger.info(`deleted:\t${filepath}`)
          type = "remove"
        }
        if (type !== "equal") {
          generateCommit = true
          changes += 1
        }
      }
    },
  })
  if (generateCommit) {
    console.log(
      `Detected ${changes} change${changes === 1 ? "" : "s"}.`,
    )
    const commitHash = await git.commit({
      ...options,
      author: context.author,
      message: "[OpenNeuro] Added local files",
    })
    await commitAnnexBranch()
    logger.info(`Committed as "${commitHash}"`)
  }
}

/**
 * `git push` and `git-annex copy --to=openneuro`
 */
async function push() {
  let completed = 0
  const annexKeys: AnnexKeyPaths = await getAnnexKeys("HEAD", logger, context)
  const annexedObjects = Object.keys(annexKeys).length
  const progress = new ProgressBar({
    title: `Transferring annexed files`,
    total: annexedObjects,
  })
  if (annexedObjects > 0) {
    await progress.render(completed)
  }
  // Git-annex copy --to=openneuro
  for (const [key, relativePath] of Object.entries(annexKeys)) {
    const checkKeyResult = await checkKey({
      url: context.repoEndpoint,
      token: context.authorization,
    }, key)
    if (checkKeyResult) {
      logger.info(`Skipping key "${key}" present on remote`)
      completed += 1
      await progress.render(completed)
    } else {
      let storeKeyResult = -1
      const maxAttempts = 3
      for (let attempt = 1; attempt <= maxAttempts; attempt++) {
        storeKeyResult = await storeKey(
          {
            url: context.repoEndpoint,
            token: context.authorization,
          },
          key,
          join(context.sourcePath, relativePath),
        )
        if (storeKeyResult !== -1) break
        if (attempt < maxAttempts) {
          logger.warn(`Failed to transfer annex object "${key}" - retrying`)
        }
      }
      if (storeKeyResult === -1) {
        logger.error(
          `Failed to transfer annex object "${key}" after ${maxAttempts} attempts`,
        )
      } else {
        completed += 1
        await progress.render(completed)
        logger.info(
          `Stored ${storeKeyResult} bytes for key "${key}" from path "${relativePath}"`,
        )
      }
    }
  }

  // Update git-annex branch first
  const localAnnexOid = await git.resolveRef({
    ...context.config(),
    ref: "git-annex",
  })
  let remoteAnnexOid
  try {
    remoteAnnexOid = await git.resolveRef({
      ...context.config(),
      ref: "refs/remotes/origin/git-annex",
    })
  } catch (err) {
    if (err instanceof Error && err.name === "NotFoundError") {
      logger.info("Remote git-annex branch not found, pushing")
      remoteAnnexOid = null
    } else {
      throw err
    }
  }

  if (localAnnexOid === remoteAnnexOid) {
    logger.info("Git-annex branch is up to date.")
  } else {
    // Fetch any new changes to the remote git-annex branch
    logger.info("Fetching git-annex branch updates.")
    await git.fetch({ ...context.config(), ref: "git-annex" })
    logger.info("Merging git-annex branch.")
    // Merge remote git-annex changes
    await git.merge(
      {
        ...context.config(),
        author: context.author,
        ours: "git-annex",
        theirs: "origin/git-annex",
      },
    )
    logger.info("Pushing git-annex branch...")
    // Git push git-annex
    await pushBranch(context, logger, "git-annex")
  }

  // Check if remote HEAD matches local HEAD
  const defaultBranch = await getDefault(context)
  const remoteRef = `refs/remotes/origin/${defaultBranch}`
  const localHeadOid = await git.resolveRef({
    ...context.config(),
    ref: "HEAD",
  })
  let remoteHeadOid
  try {
    remoteHeadOid = await git.resolveRef({
      ...context.config(),
      ref: remoteRef,
    })
  } catch (err) {
    // If the remote ref doesn't exist, it means the remote is empty or
    // the branch hasn't been pushed yet, so we should push.
    if (err instanceof Error && err.name === "NotFoundError") {
      logger.info("Remote branch not found, pushing")
      remoteHeadOid = null
    } else {
      throw err
    }
  }

  if (localHeadOid === remoteHeadOid) {
    console.log("No changes found for upload.")
  } else {
    console.log("Pushing changes...")
    // Git push
    await pushBranch(context, logger, defaultBranch)
    const url = new URL(context.repoEndpoint)
    console.log(
      `Upload complete, visit your dataset at ${url.protocol}//${url.host}/datasets/${context.datasetId}`,
    )
  }
}

// Queue of tasks to perform in order
const workQueue = new PromiseQueue()

// @ts-ignore Expected for workers
self.onmessage = (event: GitWorkerEvent) => {
  if (event.data.command === "setup") {
    context = new GitWorkerContext(
      event.data.datasetId,
      event.data.sourcePath,
      event.data.repoPath,
      event.data.repoEndpoint,
      event.data.authorization,
    )
    setupLogging(event.data.logLevel)
  } else if (event.data.command === "clone") {
    workQueue.enqueue(update, event)
  } else if (event.data.command === "clearWorktree") {
    workQueue.enqueue(clearWorktree)
  } else if (event.data.command === "add") {
    workQueue.enqueue(add, event)
  } else if (event.data.command === "commit") {
    workQueue.enqueue(commit)
  } else if (event.data.command === "push") {
    workQueue.enqueue(push)
  } else if (event.data.command === "remote-setup") {
    workQueue.enqueue(remoteSetup, event)
  } else if (event.data.command === "done") {
    workQueue.enqueue(done)
  }
}

await globalThis.postMessage({ command: "ready" })
