import { expect } from "chai";
import { ethers } from "hardhat";
import { anyValue } from "@nomicfoundation/hardhat-chai-matchers/withArgs";

async function deployRegistry() {
  const [owner, issuer, other] = await ethers.getSigners();
  const factory = await ethers.getContractFactory("SentinelRegistry");
  const registry = await factory.deploy();
  await registry.waitForDeployment();
  return { registry, owner, issuer, other };
}

const hashA = ethers.keccak256(ethers.toUtf8Bytes("sentinel-record-a"));
const hashB = ethers.keccak256(ethers.toUtf8Bytes("sentinel-record-b"));

describe("SentinelRegistry", () => {
  it("makes the deployer owner and an allowed issuer", async () => {
    const { registry, owner } = await deployRegistry();
    expect(await registry.owner()).to.equal(owner.address);
    expect(await registry.isIssuer(owner.address)).to.equal(true);
    expect(await registry.isIssuer("0x0000000000000000000000000000000000000001")).to.equal(false);
  });

  it("emits IssuerSet for the deployer on construction", async () => {
    const factory = await ethers.getContractFactory("SentinelRegistry");
    const registry = await factory.deploy();
    await registry.waitForDeployment();
    const events = await registry.queryFilter(registry.filters.IssuerSet());
    expect(events).to.have.length(1);
    const signer = await ethers.provider.getSigner();
    expect(events[0].args.issuer).to.equal(await signer.getAddress());
    expect(events[0].args.allowed).to.equal(true);
  });

  it("lets only the owner add and remove issuers", async () => {
    const { registry, owner, issuer, other } = await deployRegistry();

    await expect(registry.connect(owner).setIssuer(issuer.address, true))
      .to.emit(registry, "IssuerSet")
      .withArgs(issuer.address, true);
    expect(await registry.isIssuer(issuer.address)).to.equal(true);

    await registry.connect(owner).setIssuer(issuer.address, false);
    expect(await registry.isIssuer(issuer.address)).to.equal(false);

    await expect(registry.connect(issuer).setIssuer(other.address, true))
      .to.be.revertedWithCustomError(registry, "NotOwner");
    await expect(registry.connect(other).setIssuer(other.address, true))
      .to.be.revertedWithCustomError(registry, "NotOwner");
  });

  it("rejects anchors from a non-issuer", async () => {
    const { registry, other } = await deployRegistry();
    await expect(registry.connect(other).anchor(hashA))
      .to.be.revertedWithCustomError(registry, "NotIssuer");
    const status = await registry.status(hashA);
    expect(status.exists).to.equal(false);
  });

  it("anchors a record hash with issuer and timestamp and emits Anchored", async () => {
    const { registry } = await deployRegistry();
    // Owner is an issuer out of the box; use the owner for this case.
    const tx = await registry.anchor(hashA);
    const receipt = await tx.wait();
    const block = await ethers.provider.getBlock(receipt!.blockNumber);
    await expect(tx).to.emit(registry, "Anchored").withArgs(hashA, anyValue, anyValue);

    const [exists, revoked, anchorIssuer, timestamp] = await registry.status(hashA);
    const signer = await ethers.provider.getSigner();
    expect(exists).to.equal(true);
    expect(revoked).to.equal(false);
    expect(anchorIssuer).to.equal(await signer.getAddress());
    expect(timestamp).to.equal(BigInt(block!.timestamp));

    const events = await registry.queryFilter(registry.filters.Anchored());
    expect(events).to.have.length(1);
    expect(events[0].args.recordHash).to.equal(hashA);
    expect(events[0].args.issuer).to.equal(await signer.getAddress());
    expect(events[0].args.timestamp).to.equal(BigInt(block!.timestamp));
  });

  it("rejects a second anchor for the same record hash", async () => {
    const { registry, issuer } = await deployRegistry();
    await registry.setIssuer(issuer.address, true);
    await registry.anchor(hashA);
    await expect(registry.connect(issuer).anchor(hashA))
      .to.be.revertedWithCustomError(registry, "AlreadyAnchored");
  });

  it("returns the right status tuple for an unknown hash", async () => {
    const { registry } = await deployRegistry();
    const [exists, revoked, issuer, timestamp] = await registry.status(hashB);
    expect(exists).to.equal(false);
    expect(revoked).to.equal(false);
    expect(issuer).to.equal(ethers.ZeroAddress);
    expect(timestamp).to.equal(0n);
  });

  it("allows only the original issuer to revoke", async () => {
    const { registry, owner, issuer, other } = await deployRegistry();
    await registry.setIssuer(issuer.address, true);
    await registry.connect(issuer).anchor(hashA);

    await expect(registry.connect(owner).revoke(hashA))
      .to.be.revertedWithCustomError(registry, "NotRecordIssuer");
    await expect(registry.connect(other).revoke(hashA))
      .to.be.revertedWithCustomError(registry, "NotRecordIssuer");
    await expect(registry.connect(issuer).revoke(hashB))
      .to.be.revertedWithCustomError(registry, "UnknownRecord");

    const tx = await registry.connect(issuer).revoke(hashA);
    await expect(tx).to.emit(registry, "Revoked").withArgs(hashA, issuer.address);
    const [exists, revoked, anchorIssuer, timestamp] = await registry.status(hashA);
    expect(exists).to.equal(true);
    expect(revoked).to.equal(true);
    expect(anchorIssuer).to.equal(issuer.address);
    expect(timestamp).to.be.greaterThan(0n);
  });

  it("keeps each issuer's anchors separate and their own revoke rights", async () => {
    const { registry, owner, issuer } = await deployRegistry();
    await registry.setIssuer(issuer.address, true);
    await registry.anchor(hashA);
    await registry.connect(issuer).anchor(hashB);
    await registry.connect(issuer).revoke(hashB);

    expect((await registry.status(hashA)).revoked).to.equal(false);
    expect((await registry.status(hashB)).revoked).to.equal(true);
    expect((await registry.status(hashB)).issuer).to.equal(issuer.address);
    expect((await registry.status(hashA)).issuer).to.equal(owner.address);
  });
});
