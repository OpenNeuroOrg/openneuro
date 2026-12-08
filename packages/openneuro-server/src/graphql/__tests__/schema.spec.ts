import { vi } from "vitest"

vi.mock("ioredis", () => {
  const RedisMock = vi.fn()
  RedisMock.prototype.on = vi.fn()
  RedisMock.prototype.connect = vi.fn()
  return { default: RedisMock }
})
vi.mock("../../elasticsearch/elastic-client", () => ({
  elasticClient: {},
}))
vi.mock("../../config", () => ({
  default: {
    url: "http://localhost",
    auth: { jwt: { secret: "test-secret-for-schema-smoke" } },
    datalad: { uri: "http://localhost" },
    mongo: { url: "mongodb://localhost", dbName: "test" },
    redis: {},
  },
}))

const { mockRemovePermissions } = vi.hoisted(() => ({
  mockRemovePermissions: vi.fn(),
}))

vi.mock("../resolvers/mutation", () => ({
  default: {
    removePermissions: mockRemovePermissions,
  },
}))

import schema from "../schema"

it("builds the schema without error", () => {
  expect(schema).toBeDefined()
  expect(schema.getQueryType()).toBeDefined()
  expect(schema.getMutationType()).toBeDefined()
})

it("wires the removePermissions field to the removePermissions resolver and returns its DatasetPermissions result unmodified", async () => {
  const datasetPermissions = {
    id: "ds000001",
    userPermissions: [{ datasetId: "ds000001", userId: "5678", level: "ro" }],
  }
  mockRemovePermissions.mockResolvedValue(datasetPermissions)

  const removePermissionsField = schema.getMutationType()!.getFields()
    .removePermissions

  const result = await removePermissionsField.resolve!(
    {},
    { datasetId: "ds000001", userId: "1234" },
    {},
    {} as never,
  )

  expect(mockRemovePermissions).toHaveBeenCalledWith(
    {},
    { datasetId: "ds000001", userId: "1234" },
    {},
  )
  expect(result).toEqual(datasetPermissions)
})
