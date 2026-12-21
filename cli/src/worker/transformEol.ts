import type { FileHandle } from "node:fs/promises"

const CR = 0x0d
const LF = 0x0a

/**
 * Streaming transformation of EOL characters from CRLF to LF.
 * @param readHandle fs.open FileHandle for reading the original file
 * @param writeHandle fs.open FileHandle for writing the transformed result
 */
export async function transformEol(
  readHandle: FileHandle,
  writeHandle: FileHandle,
) {
  // 8000 is the same preamble size used by git to detect binary files
  const preamble = new Uint8Array(8000)
  const { bytesRead: initialBytes } = await readHandle.read(
    preamble,
    0,
    preamble.length,
    null,
  )
  const firstChunk = preamble.subarray(0, initialBytes)
  const isBinary = firstChunk.includes(0)

  const fileStream = new ReadableStream<Uint8Array>({
    start(controller) {
      if (initialBytes > 0) {
        controller.enqueue(firstChunk)
      }
    },
    async pull(controller) {
      const buffer = new Uint8Array(65536)
      const { bytesRead } = await readHandle.read(
        buffer,
        0,
        buffer.length,
        null,
      )
      if (bytesRead === 0) {
        controller.close()
        await readHandle.close()
      } else {
        controller.enqueue(buffer.subarray(0, bytesRead))
      }
    },
    async cancel() {
      await readHandle.close()
    },
  })
  const targetStream = new WritableStream<Uint8Array>({
    async write(chunk) {
      await writeHandle.write(chunk, 0, chunk.length, null)
    },
    async close() {
      await writeHandle.close()
    },
    async abort() {
      await writeHandle.close()
    },
  })
  if (isBinary) {
    await fileStream.pipeTo(targetStream)
    return
  }
  let pendingCR = false
  const transformStream = new TransformStream<Uint8Array, Uint8Array>({
    transform(chunk, controller) {
      if (chunk.length === 0) return
      if (!pendingCR && !chunk.includes(CR)) {
        controller.enqueue(chunk)
        return
      }
      // Worst-case output is one held CR plus the entire chunk
      const output = new Uint8Array(chunk.length + 1)
      let length = 0
      if (pendingCR && chunk[0] !== LF) {
        output[length++] = CR
      }
      pendingCR = false
      for (let i = 0; i < chunk.length; i++) {
        const byte = chunk[i]
        if (byte === CR) {
          if (i === chunk.length - 1) {
            pendingCR = true
          } else if (chunk[i + 1] !== LF) {
            output[length++] = CR
          }
        } else {
          output[length++] = byte
        }
      }
      if (length > 0) {
        controller.enqueue(output.subarray(0, length))
      }
    },
    flush(controller) {
      if (pendingCR) {
        controller.enqueue(Uint8Array.of(CR))
      }
    },
  })
  await fileStream
    .pipeThrough(transformStream)
    .pipeTo(targetStream)
}
