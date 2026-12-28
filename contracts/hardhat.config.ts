import { HardhatUserConfig, subtask } from "hardhat/config";
import { TASK_COMPILE_SOLIDITY_GET_SOURCE_PATHS } from "hardhat/builtin-tasks/task-names";
import "@nomicfoundation/hardhat-toolbox";
import * as dotenv from "dotenv";

// sources is "./" so SentinelRegistry.sol sits directly in contracts/ (spec layout).
// Skip node_modules, generated artifacts and cache when collecting Solidity files.
subtask(TASK_COMPILE_SOLIDITY_GET_SOURCE_PATHS, async (_args, _hre, runSuper) => {
  const paths: string[] = await runSuper();
  return paths.filter(
    (p) =>
      !p.includes("/node_modules/") &&
      !p.includes("/artifacts/") &&
      !p.includes("/cache/"),
  );
});

// The repo's .env lives one level above contracts/ (never committed).
dotenv.config({ path: "../.env" });

const sepoliaRpcUrl = process.env.SEPOLIA_RPC_URL || "";
const deployerPrivateKey = process.env.DEPLOYER_PRIVATE_KEY || "";

const config: HardhatUserConfig = {
  solidity: {
    version: "0.8.24",
    settings: {
      optimizer: { enabled: true, runs: 200 },
    },
  },
  paths: {
    // Solidity sources live directly in contracts/ (spec section 12 layout).
    sources: "./",
    tests: "./test",
    cache: "./cache",
    artifacts: "./artifacts",
  },
  networks: {
    sepolia: {
      url: sepoliaRpcUrl,
      accounts: deployerPrivateKey ? [deployerPrivateKey] : [],
      chainId: 11155111,
    },
  },
};

export default config;
