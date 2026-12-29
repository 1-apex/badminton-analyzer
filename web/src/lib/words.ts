const BACKENDS: Record<string, string> = {
  openvino_gpu: "Intel graphics",
  openvino_cpu: "Processor (OpenVINO)",
  onnxruntime: "Processor (ONNX)",
};

export function backendName(id: string): string {
  return BACKENDS[id] ?? id;
}

/** Engine messages name backends by id; show them in plain words. */
export function plainMessage(message: string): string {
  return message.replace(/openvino_gpu|openvino_cpu|onnxruntime/g, (id) => backendName(id));
}
