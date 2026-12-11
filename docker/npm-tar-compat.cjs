// Build-time migration of the tar callers in the pinned npm bundle.
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

const root = path.resolve(process.argv[2])
const identity = dir => JSON.parse(fs.readFileSync(path.join(root, dir, 'package.json')))
assert.equal(identity('.').name, 'npm')
assert.equal(identity('.').version, '11.19.1')
assert.equal(identity('node_modules/tar').name, 'tar')
assert.equal(identity('node_modules/tar').version, '7.5.22')

const patches = new Map()
function patch (file, sha256, transform) {
  const source = fs.readFileSync(path.join(root, file), 'utf8')
  assert.equal(createHash('sha256').update(source).digest('hex'), sha256, file)
  const result = transform(source)
  assert.notEqual(source, result, file)
  patches.set(file, result)
}

// Tar 7 propagated lstat ENOENT. Tar 8 warns and skips the selected file.
const packOptions = manifest => `{
        ...tarCreateOptions(${manifest}),
        onwarn (_code, _message, error) {
          if (error.code === 'ENOENT') {
            throw error
          }
        },
      }`

patch('lib/utils/tar.js', '6d53ea7bf72553d9b96ab41eb2cbe7f2012ad786798f9f850dde9a1618e74fff', s => s
  .replace('const stream = tar.t({', 'await tar.list({\n    input: tarball,')
  .replace('onentry (entry)', 'onEntry (entry)')
  .replace('  stream.end(tarball)\n', ''))

patch('lib/commands/stage/download.js', '2db24308b3221cb1a0260c654961727c648c4490d8910c0c10c1f4c24e0546c5', s => s
  .replace(/const stream = tar\.t\(\{[^]*?stream\.end\(tarballData\)/, `await tar.list({
      input: tarballData,
      async onEntry (entry) {
        if (entry.path === 'package/package.json') {
          manifestJson = JSON.parse(Buffer.from(await entry.bytes()).toString())
        }
      },
    })`))

patch('node_modules/pacote/lib/dir.js', '185f5bc3ec548b1a6adfe963e4ed2275159e3654b6ca0d136a45671bf642c0df', s => s
  .replace("const tar = require('tar')", "const tar = require('tar')\nconst { Readable } = require('node:stream')")
  .replace('tar.c(tarCreateOptions(this.package), files)', `Readable.fromWeb(tar.create(${packOptions('this.package')}, files))`))

patch('node_modules/pacote/lib/fetcher.js', '97dbf9a402ad3329c517aa35928da4c115a2e3a77b51f513729a8e253ee1144a', s => s
  .replace("const tar = require('tar')", "const tar = require('tar')\nconst { finished } = require('node:stream/promises')\nconst { PassThrough } = require('node:stream')")
  .replace(/  #extract \(dest, tarball\) \{[^]*?return p\n/, `  async #extract (dest, tarball) {
    // Minipass signals completion with end. Keep consuming until its integrity check finishes.
    const input = new PassThrough()
    const onError = er => input.destroy(er)
    tarball.on('error', onError)
    const done = finished(input)
    try {
      tarball.pipe(input)
      await Promise.all([done, tar.extract({
        ...this.#tarxOptions({ cwd: dest }),
        input: input.iterator({ destroyOnReturn: false }),
      }).then(() => input.resume())])
    } catch (er) {
      tarball.unpipe(input)
      input.destroy()
      tarball.destroy()
      log.warn('tar', er.message)
      log.silly('tar', er)
      throw er
    } finally {
      tarball.removeListener('error', onError)
    }
    return {
      resolved: this.resolved,
      integrity: this.integrity && String(this.integrity),
      from: this.from,
    }
`))

patch('node_modules/libnpmdiff/lib/tarball.js', 'ff15dbdd5bacdeff5500c6ef220808958e59a04af45e39d584c21743a53b9ea0', s => s
  .replace("const tar = require('tar')", "const tar = require('tar')\nconst { buffer } = require('node:stream/consumers')")
  .replace('tar.c(tarCreateOptions(manifest), files).concat()', `buffer(tar.create(${packOptions('manifest')}, files))`))

patch('node_modules/libnpmdiff/lib/untar.js', '945beeab5e36f3f0097570fb52767e51b1dd0fb5b214c32ac3028f71ea37a9f2', s => s
  .replace('const untar = (', 'const untar = async (')
  .replace('tar.list({\n    filter: (path, entry) => {', 'await tar.list({\n    input: item,\n    async onEntry (entry) {\n      const path = entry.path')
  .replace('content = entry.concat()', "content = Buffer.from(await entry.bytes()).toString('utf8')")
  .replace('        return true\n', '')
  .replace(/\n    \.on\('error'[^]*?\.end\(item\)/, '')
  .replace('    untar({', '    await untar({')
  .replace(/  \/\/ await to read all content[^]*?\n  return \{/, '  return {'))

patch('node_modules/node-gyp/lib/install.js', 'f0a0017fec48692a8eb8922b6eaff8d12f4a4eb1af4e42f23efa3e8797dff2c3', s => s
  .replace('              tar.extract({', '              async input => {\n                await tar.extract({\n                  input: input.iterator({ destroyOnReturn: false }),')
  .replace(/                strip: 1,\n                cwd: tarExtractDir,\n                filter: isValid,\n                onwarn\n              \}\)/, `                  strip: 1,
                  cwd: tarExtractDir,
                  filter: isValid,
                  onwarn
                })
                // Finish hashing even if the archive reader has released its iterator.
                input.resume()
                await require('node:stream/promises').finished(input)
              }`))

for (const [file, result] of patches) {
  fs.writeFileSync(path.join(root, file), result)
}
