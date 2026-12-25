// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Roles} from "./Roles.sol";

/// @title AnchorRegistry
/// @notice Neo Merkle root của chuỗi sự kiện theo doanh nghiệp lên chain.
///         Chỉ lưu giá trị băm (32 byte) và số sự kiện được bảo chứng; không lưu dữ liệu kinh doanh.
///         Chỉ ví được cấp quyền (isWriter) mới neo được, nên root "có trên chain" nghĩa là
///         do doanh nghiệp neo, không phải do người lạ tự ghi.
///         Trang /verify hỏi `anchoredAt(root)` với root do trình duyệt TỰ TÍNH, nên kiểm được
///         mọi đợt neo cũ, không chỉ đợt mới nhất.
contract AnchorRegistry is Roles {
    /// @notice EIP-712: ví nhà máy ký (root, eventCount) ngoài chain; relayer chỉ chuyển tiếp.
    bytes32 private constant _DOMAIN_TYPEHASH =
        keccak256("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)");
    bytes32 private constant _ANCHOR_TYPEHASH = keccak256("Anchor(bytes32 root,uint32 eventCount)");
    bytes32 private constant _NAME_HASH = keccak256("ThuocThat AnchorRegistry");
    bytes32 private constant _VERSION_HASH = keccak256("1");
    uint256 private constant _SECP256K1_HALF_N =
        0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    uint256 private immutable _cachedChainId;
    bytes32 private immutable _cachedDomainSeparator;

    struct Anchor {
        bytes32 root;
        address submitter;
        uint64 timestamp;
        uint32 eventCount;
    }

    Anchor[] private _anchors;

    constructor() {
        _cachedChainId = block.chainid;
        _cachedDomainSeparator = _buildDomainSeparator(block.chainid);
    }

    function _buildDomainSeparator(uint256 chainId) private view returns (bytes32) {
        return keccak256(abi.encode(_DOMAIN_TYPEHASH, _NAME_HASH, _VERSION_HASH, chainId, address(this)));
    }

    function DOMAIN_SEPARATOR() public view returns (bytes32) {
        if (block.chainid == _cachedChainId) return _cachedDomainSeparator;
        return _buildDomainSeparator(block.chainid);
    }

    /// @notice Digest EIP-712 mà ví nhà máy ký cho một đợt neo.
    function anchorDigest(bytes32 root, uint32 eventCount) public view returns (bytes32) {
        bytes32 structHash = keccak256(abi.encode(_ANCHOR_TYPEHASH, root, eventCount));
        return keccak256(abi.encodePacked("\x19\x01", DOMAIN_SEPARATOR(), structHash));
    }

    /// @notice Thời điểm (block.timestamp) root được neo lần đầu; 0 nếu chưa từng neo.
    mapping(bytes32 => uint64) public anchoredAt;

    event RootAnchored(
        uint256 indexed id,
        bytes32 indexed root,
        address indexed submitter,
        uint32 eventCount
    );

    /// @notice Neo một Merkle root mới. Trả về id của bản ghi (bắt đầu từ 0).
    function anchor(bytes32 root, uint32 eventCount) external onlyWriter returns (uint256 id) {
        return _anchor(root, eventCount, msg.sender);
    }

    /// @notice Neo bằng chữ ký EIP-712 của ví có quyền (ví nhà máy) do relayer gửi hộ.
    /// @dev Relayer không cần là writer; contract chỉ chấp nhận chữ ký của isWriter.
    function anchorWithSig(bytes32 root, uint32 eventCount, bytes calldata signature)
        external
        returns (uint256 id)
    {
        require(signature.length == 65, "AnchorRegistry: bad signature length");
        bytes32 digest = anchorDigest(root, eventCount);
        bytes32 r;
        bytes32 s;
        uint8 v;
        assembly {
            r := calldataload(signature.offset)
            s := calldataload(add(signature.offset, 32))
            v := byte(0, calldataload(add(signature.offset, 64)))
        }
        require(uint256(s) <= _SECP256K1_HALF_N, "AnchorRegistry: invalid s");
        require(v == 27 || v == 28, "AnchorRegistry: invalid v");
        address signer = ecrecover(digest, v, r, s);
        require(signer != address(0), "AnchorRegistry: invalid signature");
        require(isWriter[signer], "AnchorRegistry: signer not writer");
        return _anchor(root, eventCount, signer);
    }

    function _anchor(bytes32 root, uint32 eventCount, address submitter) internal returns (uint256 id) {
        require(root != bytes32(0), "AnchorRegistry: empty root");
        require(anchoredAt[root] == 0, "AnchorRegistry: root already anchored");
        id = _anchors.length;
        _anchors.push(Anchor({
            root: root,
            submitter: submitter,
            timestamp: uint64(block.timestamp),
            eventCount: eventCount
        }));
        anchoredAt[root] = uint64(block.timestamp);
        emit RootAnchored(id, root, submitter, eventCount);
    }

    /// @notice Merkle root mới nhất.
    function latestRoot() external view returns (bytes32) {
        if (_anchors.length == 0) return bytes32(0);
        return _anchors[_anchors.length - 1].root;
    }

    /// @notice Số bản ghi đã neo.
    function count() external view returns (uint256) {
        return _anchors.length;
    }

    /// @notice Lấy bản ghi theo id.
    function getAnchor(uint256 id)
        external
        view
        returns (bytes32 root, address submitter, uint64 timestamp, uint32 eventCount)
    {
        require(id < _anchors.length, "AnchorRegistry: unknown id");
        Anchor storage a = _anchors[id];
        return (a.root, a.submitter, a.timestamp, a.eventCount);
    }
}
