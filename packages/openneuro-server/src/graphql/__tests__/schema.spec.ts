import { createRequire } from "module"
import type { graphql as GraphQLFn } from "graphql"
import { vi } from "vitest"

const { graphql } = createRequire(import.meta.url)("graphql") as {
  graphql: typeof GraphQLFn
}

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

const { mockDatasets, mockRemovePermissions } = vi.hoisted(() => ({
  mockDatasets: vi.fn(),
  mockRemovePermissions: vi.fn(),
}))

vi.mock("../resolvers/query", () => ({
  default: {
    datasets: mockDatasets,
  },
}))

vi.mock("../resolvers/mutation", () => ({
  default: {
    removePermissions: mockRemovePermissions,
  },
}))

import { applyCursorToEdges } from "../../datalad/pagination"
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

it("resolves DatasetEdge.id from node.id when querying datasets edges", async () => {
  const edges = applyCursorToEdges([{ id: "ds000001" }], 0)
  mockDatasets.mockResolvedValue({
    edges,
    pageInfo: {
      hasPreviousPage: false,
      hasNextPage: false,
      startCursor: edges[0].cursor,
      endCursor: edges[0].cursor,
      count: 1,
    },
  })

  const withId = await graphql({
    schema,
    source: "{ datasets { edges { id cursor node { id } } } }",
  })
  expect(withId.errors).toBeUndefined()
  expect(withId.data).toEqual({
    datasets: {
      edges: [
        {
          id: "ds000001",
          cursor: edges[0].cursor,
          node: { id: "ds000001" },
        },
      ],
    },
  })

  const withoutId = await graphql({
    schema,
    source: "{ datasets { edges { cursor node { id } } } }",
  })
  expect(withoutId.errors).toBeUndefined()
  expect(withoutId.data).toEqual({
    datasets: {
      edges: [
        {
          cursor: edges[0].cursor,
          node: { id: "ds000001" },
        },
      ],
    },
  })
})

it("falls back to cursor for DatasetEdge.id when node.id is missing", async () => {
  const edges = applyCursorToEdges([{}], 0)
  mockDatasets.mockResolvedValue({
    edges,
    pageInfo: {
      hasPreviousPage: false,
      hasNextPage: false,
      startCursor: edges[0].cursor,
      endCursor: edges[0].cursor,
      count: 1,
    },
  })

  const result = await graphql({
    schema,
    source: "{ datasets { edges { id cursor } } }",
  })
  expect(result.errors).toBeUndefined()
  expect(result.data).toEqual({
    datasets: {
      edges: [
        {
          id: edges[0].cursor,
          cursor: edges[0].cursor,
        },
      ],
    },
  })
})
