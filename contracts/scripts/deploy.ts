import { ethers } from "hardhat";

async function main() {
  const network = await ethers.provider.getNetwork();
  if (Number(network.chainId) !== 11155111) {
    throw new Error(
      `Refusing to deploy to chain ${network.chainId}; SentinelRegistry targets Sepolia (11155111).`,
    );
  }
  if (!process.env.DEPLOYER_PRIVATE_KEY) {
    throw new Error("DEPLOYER_PRIVATE_KEY is not set; add a throwaway testnet key to .env.");
  }

  const factory = await ethers.getContractFactory("SentinelRegistry");
  const registry = await factory.deploy();
  await registry.waitForDeployment();
  const address = await registry.getAddress();
  const owner = (await ethers.provider.getSigner()).address;

  console.log(`SentinelRegistry deployed to ${address}`);
  console.log(`Owner/issuer wallet: ${owner}`);
  console.log(`Chain id: ${network.chainId} (Sepolia)`);
  console.log("");
  console.log("Next steps (never commit .env):");
  console.log(`  - Set REGISTRY_ADDRESS=${address} in .env`);
  console.log(`  - Set "registry": "${address}" in sentinel/web/config.json`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
