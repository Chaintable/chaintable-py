PROTO_DIR := chaintable/_grpc_client
GEN_DIR := $(PROTO_DIR)/_pb

.PHONY: proto

# securenvar.proto is the GetEnv-only subset of Chaintable/securenvar api/api.proto.
# search.proto is the Collection (OpenSearch) data plane, copied from Chaintable/emulator
# proxy/api/search/v1/search.proto.
# Generated stubs are checked in (no protoc at install time); rerun after editing the
# proto and commit the result — the proto-check CI diffs it.
# grpcio-tools is pinned to 1.70.0 to match blockdb-py / blockx-py / leafage-py:
#   pip install "grpcio-tools==1.70.0"
proto:
	python -m grpc_tools.protoc \
		-I$(PROTO_DIR) \
		--python_out=$(GEN_DIR) \
		--grpc_python_out=$(GEN_DIR) \
		$(PROTO_DIR)/securenvar.proto \
		$(PROTO_DIR)/search.proto
