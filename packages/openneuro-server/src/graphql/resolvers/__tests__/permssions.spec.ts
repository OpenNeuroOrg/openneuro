import { vi } from "vitest"
import { removePermissions, updatePermissions } from "../permissions"
import type { GraphQLContext } from "../../builder"

vi.mock("ioredis")
vi.mock("../../permissions", () => ({
  checkDatasetAdmin: async () => Promise.resolve(),
}))

const mockExec = vi.fn()

vi.mock("../../../models/user", () => ({
  find: () => ({
    exec: mockExec,
  }),
}))

const mockDeleteExec = vi.fn()
const mockFindExec = vi.fn()

vi.mock("../../../models/permission", () => ({
  default: {
    deleteOne: () => ({
      exec: mockDeleteExec,
    }),
    find: () => ({
      exec: mockFindExec,
    }),
  },
}))

vi.mock("../user", () => ({
  user: async (_ds: unknown, args: { id: string }) =>
    Promise.resolve({ id: args.id, name: "Test User", email: "test@test.com" }),
}))

describe("permissions resolvers", () => {
  describe("updatePermissions()", () => {
    it("throws an error when no users are found", async () => {
      mockExec.mockResolvedValue([])
      let error
      try {
        await updatePermissions(
          {},
          { datasetId: "ds01234", userEmail: "fake@test.com", level: "ro" },
          { user: "1234", userInfo: { id: "1234" } } as GraphQLContext,
        )
      } catch (err) {
        error = err
      }

      return expect(error).toBeInstanceOf(Error)
    })
  })
  describe("removePermissions()", () => {
    it("returns the updated DatasetPermissions fragment after deleting", async () => {
      mockDeleteExec.mockResolvedValue({ deletedCount: 1 })
      mockFindExec.mockResolvedValue([
        {
          toJSON: () => ({ datasetId: "ds01234", userId: "5678", level: "ro" }),
        },
      ])

      const result = await removePermissions(
        {},
        { datasetId: "ds01234", userId: "1234" },
        { user: "1234", userInfo: { id: "1234" } } as GraphQLContext,
      )

      expect(result.id).toBe("ds01234")
      expect(result.userPermissions).toHaveLength(1)
      // The remaining permission belongs to the user who was not removed
      expect(result.userPermissions[0].userId).toBe("5678")
    })
  })
})
