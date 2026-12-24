import { vi } from "vitest"
import { prepareRepoAccess } from "../git"
import type { GraphQLContext } from "../../builder"

vi.mock("ioredis")
vi.mock("../../../config")
vi.mock("../../permissions", () => ({
  checkDatasetRead: () => Promise.resolve(true),
  checkDatasetWrite: () => Promise.reject(new Error("no write access")),
}))
vi.mock("../../../libs/datalad-service", () => ({
  getDatasetEndpoint: () => 1,
}))

describe("prepareRepoAccess", () => {
  it("returns a token for logged in users", async () => {
    const context = {
      user: "1234",
      userInfo: { id: "1234", email: "test@example.com" },
    } as unknown as GraphQLContext
    const access = await prepareRepoAccess(
      {},
      { datasetId: "ds000001" },
      context,
    )
    expect(access).toEqual({ token: expect.any(String), endpoint: 1 })
  })
  it("asks anonymous users to log in, also for public datasets", async () => {
    await expect(
      prepareRepoAccess({}, { datasetId: "ds000001" }, {} as GraphQLContext),
    ).rejects.toThrow("You must be logged in")
  })
})
