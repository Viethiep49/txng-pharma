// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Roles} from "./Roles.sol";

/// @title RecallRegistry
/// @notice Công bố quyết định thu hồi lô thuốc lên chain để bên thứ ba kiểm được.
///         Chỉ ví được cấp quyền (isWriter) mới công bố được thu hồi.
contract RecallRegistry is Roles {
    struct Recall {
        bytes32 lotHash;
        uint8 level;
        address issuer;
        uint64 timestamp;
        string reason;
        string documentNo;
    }

    Recall[] private _recalls;

    event RecallPublished(
        uint256 indexed id,
        bytes32 indexed lotHash,
        uint8 level,
        address indexed issuer,
        string reason,
        string documentNo
    );

    function publishRecall(bytes32 lotHash, uint8 level, string calldata reason, string calldata documentNo)
        external
        onlyWriter
        returns (uint256 id)
    {
        require(lotHash != bytes32(0), "RecallRegistry: empty lot");
        require(level >= 1 && level <= 3, "RecallRegistry: level 1-3");
        id = _recalls.length;
        _recalls.push(Recall({
            lotHash: lotHash,
            level: level,
            issuer: msg.sender,
            timestamp: uint64(block.timestamp),
            reason: reason,
            documentNo: documentNo
        }));
        emit RecallPublished(id, lotHash, level, msg.sender, reason, documentNo);
    }

    function count() external view returns (uint256) {
        return _recalls.length;
    }

    function getRecall(uint256 id)
        external
        view
        returns (bytes32 lotHash, uint8 level, address issuer, uint64 timestamp, string memory reason, string memory documentNo)
    {
        require(id < _recalls.length, "RecallRegistry: unknown id");
        Recall storage r = _recalls[id];
        return (r.lotHash, r.level, r.issuer, r.timestamp, r.reason, r.documentNo);
    }
}
