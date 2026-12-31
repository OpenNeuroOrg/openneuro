import { join } from "@std/path"
import { default as git } from "isomorphic-git"
import { assertEquals } from "@std/assert/equals"
import { addGitFiles } from "../commands/upload.ts"
import fs from "node:fs"

/**
 * Create a repo to upload to with one commit
 */
async function setupRepo(): Promise<string> {
  const dir = await Deno.makeTempDir()
  await git.init({ fs, dir, defaultBranch: "main" })
  await Deno.writeTextFile(
    join(dir, ".gitattributes"),
    `* annex.backend=SHA256E
*.tsv annex.largefiles=largerthan=1mb
CHANGES text eol=lf annex.largefiles=nothing`,
  )
  await git.add({ fs, dir, filepath: ".gitattributes" })
  await git.commit({
    fs,
    dir,
    author: { name: "OpenNeuro", email: "git@openneuro.org" },
    message: "Test suite repo, please ignore",
  })
  return dir
}

/**
 * Run the add step of an upload in a new git worker
 */
async function runAdd(sourcePath: string, repoPath: string) {
  const worker = new Worker(new URL("./git.ts", import.meta.url).href, {
    type: "module",
  })
  try {
    await new Promise<void>((resolve, reject) => {
      worker.onerror = (event) => {
        event.preventDefault()
        reject(new Error(event.message))
      }
      worker.onmessage = async (event) => {
        if (event.data.command === "ready") {
          worker.postMessage({
            command: "setup",
            datasetId: "test_dataset",
            sourcePath,
            repoPath,
            repoEndpoint: "https://example.com/repo.git",
            authorization: "",
            logLevel: "ERROR",
          })
          await addGitFiles(worker, sourcePath)
          worker.postMessage({ command: "done" })
        } else if (event.data.command === "closed") {
          resolve()
        }
      }
    })
  } finally {
    worker.terminate()
  }
}

Deno.test("adds a changed file again after a read-only copy", async () => {
  const source = await Deno.makeTempDir()
  const repo = await setupRepo()
  const sourceFile = join(source, "participants.tsv")
  const repoFile = join(repo, "participants.tsv")

  // Annexed files are read-only until they are unlocked
  await Deno.writeTextFile(sourceFile, "participant_id\nsub-01\n")
  await Deno.chmod(sourceFile, 0o444)
  await runAdd(source, repo)
  assertEquals(await Deno.readTextFile(repoFile), "participant_id\nsub-01\n")

  await Deno.remove(sourceFile)
  await Deno.writeTextFile(sourceFile, "participant_id\nsub-01\nsub-02\n")
  await runAdd(source, repo)
  assertEquals(
    await Deno.readTextFile(repoFile),
    "participant_id\nsub-01\nsub-02\n",
  )
})

Deno.test("replaces annexed files that are now added to git", async () => {
  const source = await Deno.makeTempDir()
  const repo = await setupRepo()

  // One file which is copied and one with the EOL filter applied
  for (const name of ["participants.tsv", "CHANGES"]) {
    await Deno.writeTextFile(join(source, name), "test\n")
    // The object this points to is not present in the upload repo
    await Deno.symlink(
      join(".git", "annex", "objects", "Xk", "Mx", "key", "key"),
      join(repo, name),
    )
  }
  await runAdd(source, repo)

  for (const name of ["participants.tsv", "CHANGES"]) {
    assertEquals((await Deno.lstat(join(repo, name))).isSymlink, false)
    assertEquals(await Deno.readTextFile(join(repo, name)), "test\n")
  }
  assertEquals(await git.listFiles({ fs, dir: repo }), [
    ".gitattributes",
    "CHANGES",
    "participants.tsv",
  ])
})
