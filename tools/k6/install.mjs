import { createHash } from 'node:crypto'
import { chmod, mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { execFileSync, spawnSync } from 'node:child_process'

const version = '1.8.3'
const platformNames = { darwin: 'macos', linux: 'linux', win32: 'windows' }
const architectureNames = { arm64: 'arm64', x64: 'amd64' }
const platform = platformNames[process.platform]
const architecture = architectureNames[process.arch]
const isWindows = process.platform === 'win32'
const isMacOrWindows = process.platform === 'darwin' || isWindows

if (!platform || !architecture || (isWindows && architecture !== 'amd64')) {
  throw new Error(`Unsupported k6 platform: ${process.platform}/${process.arch}`)
}

const archiveName = `k6-v${version}-${platform}-${architecture}.${isMacOrWindows ? 'zip' : 'tar.gz'}`
const releaseUrl = `https://github.com/grafana/k6/releases/download/v${version}`
const archivePath = join(tmpdir(), archiveName)
const installDirectory = join(process.cwd(), '.tools', 'k6', version)
const binaryPath = join(installDirectory, isWindows ? 'k6.exe' : 'k6')

const installed = spawnSync(binaryPath, ['version'], { encoding: 'utf8' })
if (installed.status === 0 && installed.stdout.includes(version)) {
  console.log(`k6 ${version} already installed at ${binaryPath}`)
  process.exit(0)
}

const fetchAsset = async (name) => {
  const response = await fetch(`${releaseUrl}/${name}`)
  if (!response.ok) throw new Error(`Failed to download ${name}: ${response.status}`)
  return Buffer.from(await response.arrayBuffer())
}

const [archive, checksums] = await Promise.all([
  fetchAsset(archiveName),
  fetchAsset(`k6-v${version}-checksums.txt`),
])
const checksumLine = checksums.toString('utf8').split('\n').find((line) => line.endsWith(`  ${archiveName}`))
if (!checksumLine) throw new Error(`No published checksum found for ${archiveName}`)
const expectedHash = checksumLine.split(/\s+/)[0]
const actualHash = createHash('sha256').update(archive).digest('hex')
if (actualHash !== expectedHash) throw new Error(`Checksum mismatch for ${archiveName}`)

const extractionDirectory = await mkdtemp(join(tmpdir(), 'k6-install-'))
try {
  await writeFile(archivePath, archive)
  if (isMacOrWindows) {
    execFileSync('unzip', ['-q', archivePath, '-d', extractionDirectory])
  } else {
    execFileSync('tar', ['-xzf', archivePath, '-C', extractionDirectory])
  }

  const findBinary = async (directory) => {
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      const path = join(directory, entry.name)
      if (entry.isDirectory()) {
        const found = await findBinary(path)
        if (found) return found
      } else if (entry.name === (isWindows ? 'k6.exe' : 'k6')) {
        return path
      }
    }
    return undefined
  }

  const extractedBinary = await findBinary(extractionDirectory)
  if (!extractedBinary) throw new Error(`Archive did not contain the k6 executable: ${archiveName}`)

  await mkdir(installDirectory, { recursive: true })
  const executable = await readFile(extractedBinary)
  await writeFile(binaryPath, executable)
  if (!isWindows) await chmod(binaryPath, 0o755)

  const verification = spawnSync(binaryPath, ['version'], { encoding: 'utf8' })
  if (verification.status !== 0 || !verification.stdout.includes(version)) {
    throw new Error(`Installed binary did not report k6 ${version}: ${verification.stdout}${verification.stderr}`)
  }
  console.log(`Installed verified k6 ${version} at ${binaryPath}`)
} finally {
  await rm(extractionDirectory, { recursive: true, force: true })
  await rm(archivePath, { force: true })
}
