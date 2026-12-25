import { join, SEPARATOR } from "@std/path"
import { walk } from "@std/fs/walk"
import { default as git } from "isomorphic-git"
import { assertEquals } from "@std/assert/equals"
import { assertArrayIncludes } from "@std/assert/array-includes"
import { addGitFiles } from "../commands/upload.ts"
import fs from "node:fs"

Deno.test("adds git and annexed content given a directory of files", async (t) => {
  const testUpload = await Deno.makeTempDir()
  const testRepo = await Deno.makeTempDir()
  const testUrl = "https://example.com/repo.git"
  const textEncoder = new TextEncoder()

  await t.step("repo setup", async () => {
    await git.init({
      fs,
      dir: testRepo,
      defaultBranch: "main",
    })

    // Add .gitattributes directly here (add requires it)
    await Deno.writeFile(
      join(testRepo, ".gitattributes"),
      textEncoder.encode(`* annex.backend=SHA256E
**/.git* annex.largefiles=nothing
*.bval annex.largefiles=nothing
*.bvec annex.largefiles=nothing
*.json annex.largefiles=largerthan=1mb
*.tsv annex.largefiles=largerthan=1mb
dataset_description.json annex.largefiles=nothing
.bidsignore annex.largefiles=nothing
CHANGES annex.largefiles=nothing
README* annex.largefiles=nothing
LICENSE annex.largefiles=nothing`),
    )
    await git.add({ fs, dir: testRepo, filepath: ".gitattributes" })
    await git.commit({
      fs,
      dir: testRepo,
      author: {
        name: "OpenNeuro",
        email: "git@openneuro.org",
      },
      message: "Test suite repo, please ignore",
    })

    // dataset_description.json
    await Deno.writeFile(
      join(testUpload, "dataset_description.json"),
      textEncoder.encode(JSON.stringify({
        "Name": "Test Experiment",
        "BIDSVersion": "1.8.0",
        "DatasetType": "raw",
        "License": "CC0",
        "Authors": [
          "J. Doe",
          "J. Doe",
        ],
      })),
    )

    // An annexed nifti file
    const fakeNifti = new Uint8Array(65536)
    crypto.getRandomValues(fakeNifti)
    await Deno.mkdir(join(testUpload, "sub-01", "anat"), { recursive: true })
    await Deno.writeFile(
      join(testUpload, "sub-01", "anat", "sub-01_T1w.nii.gz"),
      fakeNifti,
    )

    // datacite.yml must never be annexed, even though this repo's
    // .gitattributes (intentionally, above) predates that rule and has no
    // matching entry for it -- regression test for
    // https://github.com/OpenNeuroOrg/openneuro/issues/3882
    await Deno.writeFile(
      join(testUpload, "datacite.yml"),
      textEncoder.encode("data:\n  attributes:\n    creators: []\n"),
    )
  })

  const worker = new Worker(new URL("../worker/git.ts", import.meta.url).href, {
    type: "module",
  })

  await t.step("git worker ready", async () => {
    // Create the git worker
    await new Promise<void>((resolve) => {
      worker.onmessage = (event) => {
        if (event.data.command === "ready") {
          resolve()
        }
      }
    })
  })

  await t.step("run git worker commands", async () => {
    // Configure worker
    worker.postMessage({
      "command": "setup",
      "datasetId": "test_dataset",
      "repoPath": testRepo,
      "repoEndpoint": testUrl,
      "authorization":
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJmNjZhNzRjNS05ZDhmLTQ2M2MtOGE2ZS1lYTE3ODljYTNiOTIiLCJlbWFpbCI6Im5lbGxAZGV2LW5lbGwuY29tIiwicHJvdmlkZXIiOiJnb29nbGUiLCJuYW1lIjoiTmVsbCBIYXJkY2FzdGxlIiwiYWRtaW4iOnRydWUsImlhdCI6MTcwMDUyNDIzNCwiZXhwIjoxNzMyMDYwMjM0fQ.5glc_uoxqcRJ4KWn2EvRR0hH-ono2MPJH0wqvcXBIOg",
      "logLevel": "INFO",
    })

    await addGitFiles(worker, testUpload)

    // Setup a way to make sure the worker is finished
    const closedPromise = new Promise((resolve) => {
      worker.onmessage = (event) => {
        if (event.data.command === "closed") {
          resolve(true)
        }
      }
    })

    worker.postMessage({ command: "commit" })

    // Close after all tasks are queued
    worker.postMessage({ command: "done" })

    // Wait until the worker says it's closed
    await closedPromise
  })

  await t.step("check repo contents", async () => {
    const expectedFiles = [
      join(".git", "refs", "heads", "main"),
      join(".git", "refs", "heads", "git-annex"),
      join(".git", "config"),
      join(".git", "HEAD"),
      join(".git", "index"),
      ".gitattributes",
      "dataset_description.json",
      "datacite.yml",
      join("sub-01", "anat", "sub-01_T1w.nii.gz"),
    ]
    let gitObjects = 0
    for await (
      const walkEntry of walk(testRepo, {
        includeDirs: false,
        includeSymlinks: true,
      })
    ) {
      const relativePath = walkEntry.path.split(testRepo + SEPARATOR)[1]
      if (relativePath.startsWith(`.git${SEPARATOR}objects${SEPARATOR}`)) {
        gitObjects += 1
      } else {
        assertArrayIncludes(expectedFiles, [relativePath])
      }
    }
    assertEquals(gitObjects, 16)

    // The annexed nifti is checked out as a symlink into .git/annex/objects
    const niftiStat = await Deno.lstat(
      join(testRepo, "sub-01", "anat", "sub-01_T1w.nii.gz"),
    )
    assertEquals(niftiStat.isSymlink, true)

    // datacite.yml must be a plain file, not an annex symlink -- this is
    // the regression check for
    // https://github.com/OpenNeuroOrg/openneuro/issues/3882
    const dataciteStat = await Deno.lstat(join(testRepo, "datacite.yml"))
    assertEquals(dataciteStat.isSymlink, false)
    assertEquals(dataciteStat.isFile, true)
  })
})
