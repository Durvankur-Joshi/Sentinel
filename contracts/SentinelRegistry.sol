// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title SentinelRegistry
/// @notice Anchors a 32-byte record hash on-chain with its issuer and timestamp.
///         Only the 32-byte hash is stored; never names, disclosures, salts or logs.
contract SentinelRegistry {
    struct Anchor { address issuer; uint64 timestamp; bool revoked; }

    address public owner;
    mapping(address => bool) public isIssuer;
    mapping(bytes32 => Anchor) public anchors;

    event Anchored(bytes32 indexed recordHash, address indexed issuer, uint64 timestamp);
    event Revoked(bytes32 indexed recordHash, address indexed issuer);
    event IssuerSet(address indexed issuer, bool allowed);

    error NotOwner(); error NotIssuer(); error AlreadyAnchored(); error UnknownRecord(); error NotRecordIssuer();

    constructor() { owner = msg.sender; isIssuer[msg.sender] = true; emit IssuerSet(msg.sender, true); }

    function setIssuer(address who, bool allowed) external {
        if (msg.sender != owner) revert NotOwner();
        isIssuer[who] = allowed; emit IssuerSet(who, allowed);
    }

    function anchor(bytes32 recordHash) external {
        if (!isIssuer[msg.sender]) revert NotIssuer();
        if (anchors[recordHash].timestamp != 0) revert AlreadyAnchored();
        anchors[recordHash] = Anchor(msg.sender, uint64(block.timestamp), false);
        emit Anchored(recordHash, msg.sender, uint64(block.timestamp));
    }

    function revoke(bytes32 recordHash) external {
        Anchor storage a = anchors[recordHash];
        if (a.timestamp == 0) revert UnknownRecord();
        if (a.issuer != msg.sender) revert NotRecordIssuer();
        a.revoked = true; emit Revoked(recordHash, msg.sender);
    }

    function status(bytes32 recordHash) external view returns (bool exists, bool revoked, address issuer, uint64 timestamp) {
        Anchor memory a = anchors[recordHash];
        return (a.timestamp != 0, a.revoked, a.issuer, a.timestamp);
    }
}
